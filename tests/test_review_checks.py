import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from se02.domain import CodeArtifact, ReviewIssue, Task, ValidationError
from se02.providers import MockProvider
from se02.workflow import Workflow, WorkflowConfig, check_python_syntax


TASK = Task(task_id="sum", description="实现 total(values)，空列表返回 0")


def submission(source):
    return CodeArtifact(artifact_id="submission", version=1, source=source, explanation="用户提交")


def read_report(result, index):
    path = Path(result.run_dir) / "reviews" / f"review_{index}.json"
    return json.loads(path.read_text(encoding="utf-8"))


class ReviewChecksTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.provider = Mock(wraps=MockProvider())

    def test_ordered_checks_stop_at_first_issue_and_respect_zero_budget(self):
        issue = ReviewIssue(issue_id="MISSING_TOTAL", severity="major",
                            description="缺少 total 函数", suggestion="实现 total(values)")
        first, second, last = Mock(return_value=None), Mock(return_value=issue), Mock()
        code = submission("pass")
        workflow = Workflow(self.provider, root=self.root, review_checks=[first, second, last])
        result = workflow.run(TASK, WorkflowConfig(max_repairs=0), initial_code=code)
        first.assert_called_once_with(TASK, code)
        second.assert_called_once_with(TASK, code)
        last.assert_not_called()
        self.provider.complete.assert_not_called()
        self.assertEqual(result.state.status, "needs_attention")
        self.assertEqual(result.state.repair_count, 0)
        self.assertEqual(read_report(result, 0)["issues"], [issue.to_dict()])

    def test_invalid_upload_is_repaired_and_checked_again_before_model_review(self):
        check = Mock(wraps=check_python_syntax)
        workflow = Workflow(self.provider, root=self.root, review_checks=(check,))
        result = workflow.run(TASK, initial_code=submission("def total(values)\n    return sum(values)"))
        self.assertEqual(result.state.status, "succeeded", result.state.error)
        self.assertEqual([call.args[1].version for call in check.call_args_list], [1, 2])
        requests = [call.args[0] for call in self.provider.complete.call_args_list]
        self.assertEqual([r.role for r in requests], ["fixer", "reviewer"])
        rejected = read_report(result, 0)
        self.assertEqual(rejected, requests[0].review.to_dict())
        self.assertEqual(rejected["issues"][0]["issue_id"], "PYTHON_SYNTAX")
        self.assertIn("第 1 行", rejected["issues"][0]["description"])
        self.assertEqual(read_report(result, 1)["verdict"], "pass")
        messages = (Path(result.run_dir) / "messages.jsonl").read_text(encoding="utf-8")
        self.assertEqual([(m["sender"], m["payload_ref"]) for m in map(json.loads, messages.splitlines())
                          if m["receiver"] == "fixer" and m["kind"] == "review"],
                         [("reviewer", "reviews/review_0.json")])

    def test_syntax_check_never_executes_code_and_detects_compile_errors(self):
        self.assertIsNone(check_python_syntax(TASK, submission("raise RuntimeError('never run')")))
        for source in ("return 42", "if True:\npass", "x = '\x00'"):
            with self.subTest(source=source):
                self.assertEqual(check_python_syntax(TASK, submission(source)).severity, "blocker")

    def test_valid_generated_code_still_uses_registered_reviewer(self):
        from se02.agents import ReviewAgent

        reviewer = ReviewAgent(MockProvider("always_reject"))
        checks = [Mock(return_value=None)]
        workflow = Workflow(self.provider, root=self.root,
                            agents={"reviewer": reviewer}, review_checks=checks)
        check = checks.pop()
        result = workflow.run(TASK, WorkflowConfig(max_repairs=0))
        check.assert_called_once()
        self.assertEqual(result.state.status, "needs_attention")
        self.assertEqual(self.provider.complete.call_count, 1)

    def test_broken_checks_fail_at_review_without_calling_provider(self):
        for check in (Mock(return_value=False), Mock(side_effect=RuntimeError("broken check"))):
            with self.subTest(check=check):
                workflow = Workflow(self.provider, root=self.root, review_checks=(check,))
                result = workflow.run(TASK, initial_code=submission("pass"))
                self.assertEqual(result.state.status, "failed")
                self.assertEqual(result.state.current_node, "review_0")
                self.assertIsNone(result.final_review_ref)
                self.provider.complete.assert_not_called()

    def test_invalid_registration_is_rejected_before_creating_a_run(self):
        for checks in (None, "syntax", [None], {len}):
            with self.subTest(checks=checks), self.assertRaises(ValidationError):
                Workflow(self.provider, root=self.root, review_checks=checks)
        self.assertEqual(list(self.root.iterdir()), [])
