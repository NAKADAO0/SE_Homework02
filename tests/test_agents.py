import json
import unittest
from dataclasses import replace

from se02.agents import AgentInput, CodingAgent, ReviewAgent, RepairAgent
from se02.domain import CodeArtifact, FixResult, ProviderError, ReviewReport, Task, ValidationError
from se02.providers import MockProvider


TASK = Task(task_id="sum", description="实现 total(values)，空列表返回 0")


class ResponseProvider:
    """Capture a real role request and substitute only the external response."""

    def __init__(self, response):
        self.response = response
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        return self.response


class AgentTests(unittest.TestCase):
    def test_three_roles_pass_current_context_with_distinct_prompts(self):
        mock = MockProvider("repair_pass")

        class Capture:
            def __init__(self):
                self.requests = []

            def complete(self, request):
                self.requests.append(request)
                return mock.complete(request)

        provider = Capture()
        artifact = CodingAgent(provider).run(AgentInput(task=TASK))
        report = ReviewAgent(provider).run(AgentInput(task=TASK, code=artifact))
        fixed = RepairAgent(provider).run(AgentInput(task=TASK, code=artifact, review=report))
        self.assertIsInstance(fixed, FixResult)
        self.assertEqual([r.role for r in provider.requests], ["coder", "reviewer", "fixer"])
        self.assertEqual(len({r.system_prompt for r in provider.requests}), 3)
        self.assertTrue(all(r.system_prompt.strip() for r in provider.requests))
        self.assertEqual(provider.requests[1].code, artifact)
        self.assertEqual(provider.requests[2].review, report)
        self.assertTrue(all(r.task == TASK for r in provider.requests))
        self.assertEqual(fixed.code_artifact.version, 2)

    def test_coder_rejects_non_initial_code(self):
        artifact = CodingAgent(MockProvider()).run(AgentInput(task=TASK))
        response = replace(artifact, artifact_id="v2", version=2, parent_version=1).to_dict()
        with self.assertRaises(ValidationError):
            CodingAgent(ResponseProvider(json.dumps(response))).run(AgentInput(task=TASK))

    def test_strict_response_rejects_fences_duplicate_keys_constants_and_bad_types(self):
        for response in ('not json', '```json\n{}\n```', '[]', 'null', 1,
                         '{"version":1,"version":2}', '{"version":NaN}',
                         '{"task_id":"unexpected"}', '{"version":Infinity}'):
            with self.subTest(response=response), self.assertRaises(ValidationError):
                CodingAgent(ResponseProvider(response)).run(AgentInput(task=TASK))

    def test_reviewer_rejects_report_bound_to_other_version(self):
        artifact = CodingAgent(MockProvider()).run(AgentInput(task=TASK))
        report = ReviewReport(artifact_version=2, verdict="pass", issues=(), summary="通过")
        with self.assertRaises(ValidationError):
            ReviewAgent(ResponseProvider(json.dumps(report.to_dict()))).run(AgentInput(task=TASK, code=artifact))

    def test_review_distinguishes_satisfied_and_missed_case_fields(self):
        from se02.agents import RequirementsAgent

        mock = MockProvider("repair_pass")
        code = CodingAgent(mock).run(AgentInput(task=TASK))
        criteria = RequirementsAgent(mock).run(AgentInput(task=TASK))
        context = AgentInput(task=TASK, code=code, criteria=criteria)
        good = ReviewAgent(mock).run(context).to_dict()
        met = next(row for row in good["assessments"] if row["status"] == "met")
        met["issue_id"] = good["issues"][0]["issue_id"]
        provider = ResponseProvider(json.dumps(good))
        with self.assertRaisesRegex(ValidationError, "satisfied case"):
            ReviewAgent(provider).run(context)
        prompt = provider.requests[0].system_prompt
        self.assertIn("omit issue_id", prompt)
        self.assertIn('"status":"missed"', prompt)
        self.assertNotIn(TASK.description, prompt)
        met.pop("issue_id")
        valid = ReviewAgent(ResponseProvider(json.dumps(good))).run(context)
        self.assertEqual(valid.verdict, "fail")

    def test_reviewer_shape_limits_fields_and_does_not_promote_task_text(self):
        from se02.agents import RequirementsAgent

        mock = MockProvider("repair_pass")
        code = CodingAgent(mock).run(AgentInput(task=TASK))
        plan = RequirementsAgent(mock).run(AgentInput(task=TASK))
        for criteria in (None, plan):
            context = AgentInput(task=TASK, code=code, criteria=criteria)
            report = ReviewAgent(mock).run(context).to_dict()
            provider = ResponseProvider(json.dumps(report | {"task_id": TASK.task_id}))
            with self.assertRaisesRegex(ValidationError, "unknown fields"):
                ReviewAgent(provider).run(context)
            prompt = provider.requests[0].system_prompt
            shape = json.loads(prompt.split("OUTPUT SHAPE\\n")[-1])
            self.assertEqual(set(shape), set(report))
            self.assertEqual(shape["artifact_version"], "<integer from code.version>")
            self.assertNotIn(TASK.description, prompt)
            self.assertNotIn(code.source, prompt)
            if criteria:
                self.assertEqual([x["case_id"] for x in shape["assessments"]],
                                 [x.case_id for x in criteria.cases])

    def test_repair_rejects_incomplete_issue_mapping(self):
        p = MockProvider("repair_pass")
        artifact = CodingAgent(p).run(AgentInput(task=TASK))
        report = ReviewAgent(p).run(AgentInput(task=TASK, code=artifact))
        fixed = RepairAgent(p).run(AgentInput(task=TASK, code=artifact, review=report))
        response = fixed.to_dict() | {"changes": {}}
        with self.assertRaises(ValidationError):
            RepairAgent(ResponseProvider(json.dumps(response))).run(AgentInput(task=TASK, code=artifact, review=report))

    def test_repair_prompt_has_exact_envelope_and_rejects_stray_top_level_keys(self):
        mock = MockProvider("repair_pass")
        code = CodingAgent(mock).run(AgentInput(task=TASK))
        review = ReviewAgent(mock).run(AgentInput(task=TASK, code=code))
        context = AgentInput(task=TASK, code=code, review=review)
        fixed = RepairAgent(mock).run(context).to_dict()
        provider = ResponseProvider(json.dumps(fixed | {"assessment": "not allowed"}))
        with self.assertRaises(ValidationError):
            RepairAgent(provider).run(context)
        prompt = provider.requests[0].system_prompt
        shape = json.loads(prompt.split("OUTPUT SHAPE\n")[-1])
        self.assertEqual(set(shape), {"code_artifact", "changes"})
        self.assertEqual(set(shape["code_artifact"]), set(fixed["code_artifact"]))
        self.assertEqual(shape["code_artifact"]["parent_version"], 1)
        self.assertEqual(shape["code_artifact"]["version"], 2)
        self.assertEqual(set(shape["changes"]), set(fixed["changes"]))
        self.assertNotIn(code.source, prompt)

    def test_bounded_roles_receive_supported_alternatives_without_private_data(self):
        mock = MockProvider("repair_pass")
        code = CodingAgent(mock).run(AgentInput(task=TASK))
        report = ReviewAgent(mock).run(AgentInput(task=TASK, code=code))
        for agent, context in (
            (CodingAgent(mock), AgentInput(task=TASK)),
            (RepairAgent(mock), AgentInput(task=TASK, code=code, review=report)),
        ):
            prompt = agent._prompt(replace(context, bounded_python=True))
            self.assertIn("append", prompt)
            self.assertIn("pop", prompt)
            self.assertIn("sequence repetition", prompt)
            self.assertIn("integer", prompt)
            self.assertNotIn(TASK.description, prompt)
            self.assertNotIn("sequence repetition", agent._prompt(context))

    def test_related_model_and_local_issues_keep_separate_change_entries(self):
        mock = MockProvider("repair_pass")
        code = CodingAgent(mock).run(AgentInput(task=TASK))
        report = ReviewAgent(mock).run(AgentInput(task=TASK, code=code))
        context = AgentInput(task=TASK, code=code, review=report)
        fix = RepairAgent(mock).run(context).to_dict()
        local = replace(report.issues[0], issue_id="BEHAVIOR_1")
        merged = replace(report, issues=(*report.issues, local))
        combined = replace(context, review=merged, bounded_python=True)
        provider = ResponseProvider(json.dumps(fix))
        with self.assertRaisesRegex(ValidationError, "every review issue"):
            RepairAgent(provider).run(combined)
        prompt = provider.requests[0].system_prompt
        self.assertIn("same edit", prompt)
        shape = json.loads(prompt.split("OUTPUT SHAPE\n")[-1])
        self.assertEqual(list(shape["changes"]), [i.issue_id for i in merged.issues])
        fix["changes"][local.issue_id] = "同时修复相同原因引起的边界问题。"
        RepairAgent(ResponseProvider(json.dumps(fix))).run(combined)

    def test_invalid_context_never_calls_provider(self):
        p = ResponseProvider("{}")
        with self.assertRaises(ValidationError):
            ReviewAgent(p).run(AgentInput(task=TASK))
        with self.assertRaises(ValidationError):
            RepairAgent(p).run(AgentInput(task=TASK))
        self.assertEqual(p.requests, [])

    def test_provider_failure_remains_a_provider_error(self):
        with self.assertRaises(ProviderError):
            CodingAgent(MockProvider("call_failure")).run(AgentInput(task=TASK))


if __name__ == "__main__":
    unittest.main()
