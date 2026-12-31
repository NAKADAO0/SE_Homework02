"""The analyst defines stable examples. Only a review of the current code can satisfy them."""

from dataclasses import replace
import json
import unittest

from se02.agents import AgentInput, CodingAgent, RepairAgent, RequirementsAgent, ReviewAgent
from se02.domain import AcceptancePlan, Task, ValidationError
from se02.providers import MockProvider, ProviderRequest

TASK = Task(task_id="sum", description="实现 total(values)，空列表必须返回 0。")


class CriteriaTests(unittest.TestCase):
    def setUp(self):
        self.provider = MockProvider("repair_pass")
        self.plan = RequirementsAgent(self.provider).run(AgentInput(task=TASK))
        self.v1 = CodingAgent(self.provider).run(AgentInput(task=TASK, criteria=self.plan))
        self.context = AgentInput(task=TASK, criteria=self.plan, code=self.v1)
        self.review = ReviewAgent(self.provider).run(self.context)

    def test_analysis_is_independent_and_requires_normal_and_boundary_examples(self):
        self.assertIsInstance(self.plan, AcceptancePlan)
        self.assertEqual(self.plan.function_name, "total")
        self.assertEqual({case.kind for case in self.plan.cases}, {"normal", "boundary"})
        self.assertEqual(AcceptancePlan.from_dict(self.plan.to_dict()), self.plan)
        for cases in (self.plan.cases[:1], self.plan.cases * 2,
                      tuple(replace(case, kind="normal") for case in self.plan.cases)):
            with self.assertRaises(ValidationError):
                replace(self.plan, cases=cases)
        with self.assertRaises(ValidationError):
            replace(self.plan, function_name="return")
        with self.assertRaises(ValidationError):
            ProviderRequest(role="analyst", task=TASK, code=self.v1)
        with self.assertRaises(ValidationError):
            ProviderRequest(role="analyst", task=TASK, criteria=self.plan)
        with self.assertRaises(ValidationError):
            ProviderRequest(role="coder", task=replace(TASK, task_id="other"), criteria=self.plan)

    def test_each_review_must_account_for_every_case_on_the_same_version(self):
        self.assertEqual(self.review.verdict, "fail")
        failed = next(item for item in self.review.assessments if item.status == "missed")
        self.assertEqual(failed.issue_id, "EMPTY_SUM")
        self.assertEqual(failed.line, 2)
        fixed = RepairAgent(self.provider).run(replace(self.context, review=self.review))
        self.assertIn(failed.issue_id, fixed.changes)
        reviewed = ReviewAgent(self.provider).run(replace(self.context, code=fixed.code_artifact))
        self.assertEqual(reviewed.verdict, "pass")
        self.assertTrue(all(item.status == "met" for item in reviewed.assessments))
        self.assertEqual([x.case_id for x in reviewed.assessments], [x.case_id for x in self.plan.cases])
        self.assertNotIn("assessments", replace(reviewed, assessments=()).to_dict())

    def test_incomplete_or_invented_evidence_never_allows_approval(self):
        items = self.review.assessments
        for changes in ({"assessments": ()}, {"assessments": items[:1]},
                        {"assessments": items + items},
                        {"assessments": (replace(items[0], case_id="extra"), *items[1:])},
                        {"assessments": (replace(items[0], line=999), *items[1:])},
                        {"assessments": tuple(replace(x, issue_id="absent") if x.status == "missed"
                                              else x for x in items)},
                        {"verdict": "pass", "issues": ()}):
            with self.subTest(fields=list(changes)), self.assertRaises(ValidationError):
                replace(self.review, **changes).validate_criteria(self.v1, self.plan)

    def test_mismatched_analysis_is_rejected_at_the_agent_boundary(self):
        payload = replace(self.plan, task_id="foreign").to_dict()

        class Foreign:
            def complete(self, request):
                return json.dumps(payload)

        with self.assertRaises(ValidationError):
            RequirementsAgent(Foreign()).run(AgentInput(task=TASK))
