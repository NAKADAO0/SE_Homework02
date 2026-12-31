"""End-to-end acceptance routing, repair, local checks and archive verification."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from se02.domain import CodeArtifact, Task, ValidationError
from se02.inspection import inspect_run
from se02.inspection.summary import summarize
from se02.providers import MockProvider
from se02.providers.mock import BAD_CODE
from se02.workflow import Workflow, WorkflowConfig

TASK = Task(task_id="arithmetic", description="实现 total(values)，空列表返回 0。")


class AnalystWorkflowTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def workflow(self, scenario="repair_pass", *, source=None, budget=2, agents=None):
        self.provider = Mock(wraps=MockProvider(scenario))
        code = None if source is None else CodeArtifact(
            artifact_id="original", version=1, source=source, explanation="upload"
        )
        result = Workflow(self.provider, root=self.root, agents=agents).run(
            TASK, WorkflowConfig(with_analyst=True, max_repairs=budget), initial_code=code,
        )
        self.directory = Path(result.run_dir)
        self.requests = [item.args[0] for item in self.provider.complete.call_args_list]
        return inspect_run(self.directory)

    def test_one_independent_plan_is_delivered_to_each_consumer_and_rechecked(self):
        archive = self.workflow()
        self.assertEqual(archive.state.status, "succeeded", archive.state.error)
        self.assertEqual([r.role for r in self.requests], ["analyst", "coder", "reviewer", "fixer", "reviewer"])
        self.assertEqual(len({r.system_prompt for r in self.requests}), 4)
        self.assertIsNone(self.requests[0].code)
        self.assertIsNone(self.requests[0].criteria)
        self.assertTrue(all(r.criteria == archive.criteria for r in self.requests[1:]))
        self.assertIsNone(self.requests[-1].review)
        self.assertEqual(self.requests[3].review, archive.reviews[0])
        self.assertEqual([x.criteria_sha256 for x in archive.reviews], [archive.criteria.digest()] * 2)
        self.assertEqual([m.receiver for m in archive.messages if m.kind == "criteria"],
                         ["coder", "reviewer", "fixer", "reviewer"])
        summary = summarize(archive)
        self.assertEqual(summary["message_count"], 16)
        self.assertEqual(summary["versions"][0]["cases"]["EMPTY"], "missed")
        self.assertEqual(summary["versions"][1]["cases"]["EMPTY"], "met")
        self.assertNotIn("total([])", json.dumps(summary))

    def test_upload_keeps_source_and_skips_coder(self):
        original = BAD_CODE.replace("\n", "\r\n")
        archive = self.workflow(source=original)
        self.assertEqual(archive.versions[0].source, original)
        self.assertEqual([r.role for r in self.requests], ["analyst", "reviewer", "fixer", "reviewer"])
        self.assertEqual(archive.state.status, "succeeded")

    def test_bom_and_crlf_do_not_change_the_original_or_cause_a_false_syntax_error(self):
        original = "\ufeff" + BAD_CODE.replace("\n", "\r\n")
        archive = self.workflow(source=original)
        self.assertEqual(archive.versions[0].source, original)
        self.assertEqual(archive.reviews[0].issues[0].issue_id, "EMPTY_SUM")
        self.assertEqual(archive.state.status, "succeeded")

    def test_missing_entry_point_blocks_acceptance_without_executing_code(self):
        sentinel = self.root / "should-not-exist"
        source = f"open({str(sentinel)!r}, 'w')\ndef wrong_name(values): return 42"
        archive = self.workflow(source=source)
        self.assertFalse(sentinel.exists())
        self.assertEqual([r.role for r in self.requests], ["analyst", "fixer", "reviewer"])
        self.assertEqual(archive.state.status, "succeeded", archive.state.error)
        rejected = archive.reviews[0]
        self.assertEqual(rejected.issues[0].issue_id, "MISSING_ENTRY_POINT")
        self.assertTrue(all(x.status == "blocked" for x in rejected.assessments))
        self.assertEqual(set(archive.fixes[0].changes), {"MISSING_ENTRY_POINT"})

    def test_syntax_error_and_zero_budget_require_attention(self):
        archive = self.workflow(source="def total(: pass", budget=0)
        self.assertEqual(archive.state.status, "needs_attention")
        self.assertEqual(archive.reviews[0].issues[0].issue_id, "PYTHON_SYNTAX")
        self.assertEqual([r.role for r in self.requests], ["analyst"])

    def test_budget_and_provider_failure_remain_inspectable(self):
        for scenario, status, repairs in (("direct_pass", "succeeded", 0), ("always_reject", "needs_attention", 2),
                                           ("call_failure", "failed", 0)):
            with self.subTest(scenario=scenario):
                archive = self.workflow(scenario)
                self.assertEqual(archive.state.status, status)
                self.assertEqual(archive.state.repair_count, repairs)
                if scenario == "call_failure":
                    self.assertIsNone(archive.criteria)
                    self.assertEqual(archive.state.current_node, "analyst")
                    self.assertFalse(archive.versions)

    def test_custom_review_cannot_skip_evidence(self):
        from se02.agents import ReviewAgent

        class Incomplete:
            role = "reviewer"

            def run(self, context):
                report = ReviewAgent(MockProvider()).run(context)
                return replace(report, assessments=())

        archive = self.workflow("direct_pass", agents={"reviewer": Incomplete()})
        self.assertEqual(archive.state.status, "failed")
        self.assertEqual(archive.state.current_node, "review_0")
        self.assertFalse(archive.reviews)

    def test_changed_criteria_cannot_reuse_an_old_review(self):
        self.workflow()
        file = self.directory / "criteria.json"
        doc = json.loads(file.read_text("utf-8"))
        doc["cases"][1]["expected"] = "999"
        file.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(ValidationError):
            inspect_run(self.directory)

    def test_demo_cli_and_inspect_show_the_source_of_the_decision(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from se02.cli import main

        response = StringIO()
        with redirect_stdout(response):
            status = main(["demo", "--scenario", "repair_pass", "--with-analyst",
                           "--quiet", "--output-dir", str(self.root), "--json"])
        self.assertEqual(status, 0)
        data = json.loads(response.getvalue())
        report = StringIO()
        with redirect_stdout(report):
            self.assertEqual(main(["inspect", data["run_dir"]]), 0)
        self.assertIn("EMPTY=missed", report.getvalue())
        self.assertIn("EMPTY=met", report.getvalue())

    def test_analyst_option_rejects_non_boolean_values(self):
        with self.assertRaises(ValidationError):
            WorkflowConfig(with_analyst=1)
