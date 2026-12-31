"""Independent role requests and handoffs for cross-file modifications."""

import json
import unittest

from http_fixture import completion, http_service
from se02.domain import ValidationError
from se02.projects.workflow import ProjectWorkflow
from se02.providers import HttpProvider

SCOPE = {"fees.py": "def fee(n): return n\n", "store.py": "from fees import fee\nprice = fee(3)\n"}
TASK = "让计费函数显式接收单价，调用方传入 2。"
PLAN = {"summary": "调整计价约定", "steps": [{"path": p, "action": "统一单价参数"} for p in SCOPE]}
PASS = {"verdict": "pass", "summary": "调用与签名相符", "issues": []}


def patch(path, before, after):
    return {"path": path, "reason": "同步函数签名", "edits": [{"before": before, "after": after}]}


def changes(*edits):
    return {"summary": "更新单价", "changes": list(edits)}


RATE = patch("fees.py", "fee(n): return n", "fee(n, unit): return n * unit")
CLIENT = patch("store.py", "fee(3)", "fee(3, 2)")


class Script:
    def __init__(self, *responses):
        self.items = iter(responses)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        result = next(self.items)
        return result if isinstance(result, str) else json.dumps(result)


class CollaborationTests(unittest.TestCase):
    def test_integration_check_can_veto_approval_then_fixer_receives_updated_files(self):
        old_client = patch("store.py", "price =", "amount =")
        script = Script(PLAN, changes(RATE, old_client), PASS, changes(CLIENT), PASS)
        events = []
        result = ProjectWorkflow(script).run(TASK, SCOPE, progress=events.append)
        self.assertEqual([x.role for x in script.requests], ["analyst", "coder", "reviewer", "fixer", "reviewer"])
        self.assertEqual(len({x.system_prompt for x in script.requests}), 4)
        self.assertEqual(script.requests[1].context["plan"], PLAN)
        ctx = script.requests[3].context
        self.assertIn("amount =", ctx["files"]["store.py"])
        self.assertIn("签名", str(ctx["issues"]))
        self.assertEqual((result.status, result.repairs), ("succeeded", 1))
        self.assertEqual(set(result.changes), set(SCOPE))
        self.assertIn("amount = fee(3, 2)", result.changes["store.py"])
        self.assertEqual(result.steps[2]["status"], "revise")
        self.assertEqual(result.steps[-1]["status"], "pass")
        self.assertEqual(events[0][0]["status"], "running")
        self.assertEqual(events[-1], result.steps)

    def test_reviewer_feedback_uses_limited_budget(self):
        fail = dict(verdict="revise", issues=[{"path": "store.py", "reason": "业务金额还需核对"}],
                    summary="请核对单价")
        for budget in (0, 1):
            script = Script(PLAN, changes(RATE, CLIENT), fail, changes(patch("store.py", "price", "total")), fail)
            result = ProjectWorkflow(script).run(TASK, SCOPE, max_repairs=budget)
            self.assertEqual(result.status, "needs_attention")
            self.assertEqual(len(script.requests), 3 + 2 * budget)
            self.assertEqual(result.repairs, budget)

    def test_invalid_batch_retains_original_then_recovers_or_stops(self):
        for bad in (changes(RATE), changes(RATE, patch("../store.py", "x", "y")),
                    changes(RATE, patch("store.py", "nope", "new")), 'malformed'):
            with self.subTest(bad=bad):
                script = Script(PLAN, bad, changes(RATE, CLIENT), PASS)
                result = ProjectWorkflow(script).run(TASK, SCOPE)
                self.assertEqual(result.status, "succeeded")
                self.assertEqual(script.requests[2].role, "fixer")
                self.assertEqual(script.requests[2].context["files"], SCOPE)
                self.assertNotIn("malformed", json.dumps(result.steps))
                final = ProjectWorkflow(Script(PLAN, bad)).run(TASK, SCOPE, max_repairs=0)
                self.assertEqual((final.status, final.changes), ("needs_attention", {}))

    def test_planner_and_reviewer_fail_closed(self):
        for bad in ("{}", '{"a":1,"a":2}', PLAN | {"steps": []},
                    PLAN | {"steps": [{"path": "no.py", "action": "新增"}]}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                ProjectWorkflow(Script(bad)).run(TASK, SCOPE)
        for bad in (PASS | {"extra": "x"}, PASS | {"issues": [{"path": "fees.py", "reason": "x"}]},
                    PASS | {"verdict": "revise"}, PASS | {"summary": "dont-echo-this"}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                ProjectWorkflow(Script(PLAN, changes(RATE, CLIENT), bad), secret="dont-echo-this").run(TASK, SCOPE)

    def test_http_reuses_adapter_with_no_unselected_data_or_credential_in_request(self):
        actions = []
        for obj in (PLAN, changes(RATE, CLIENT), PASS):
            value = completion(json.dumps(obj))
            value.update(model="unit", usage={"prompt_tokens": 40, "completion_tokens": 10})
            actions.append({"body": value})
        with http_service(actions) as (base, calls):
            http = HttpProvider(base_url=base, model="unit", api_key="fixture-placeholder")
            result = ProjectWorkflow(http).run(TASK, SCOPE)
        self.assertEqual(result.status, "succeeded")
        self.assertEqual([s["usage"][0]["model"] for s in result.steps], ["unit"] * 3)
        for role, record in zip(("analyst", "coder", "reviewer"), calls, strict=True):
            body = record["body"]
            self.assertNotIn("fixture-placeholder", json.dumps(body))
            user = json.loads(body["messages"][1]["content"])
            self.assertEqual((user["role"], user["project"]["task"]), (role, TASK))
            self.assertEqual(set(user["project"]["files"]), set(SCOPE))
            self.assertEqual(body["response_format"]["type"], "json_object")

    def test_new_path_and_context_only_files(self):
        scope = SCOPE | {"readme.md": "example", "helpers.py": ""}
        extra = patch("helpers.py", "", "COUNT = 2\n")
        plan = PLAN | {"steps": PLAN["steps"] + [{"path": "helpers.py", "action": "提供计数"}]}
        script = Script(plan, changes(RATE, CLIENT, extra), PASS)
        result = ProjectWorkflow(script).run(TASK, scope, additions=["helpers.py"])
        self.assertEqual(result.changes["helpers.py"], "COUNT = 2\n")
        self.assertNotIn("readme.md", result.changes)
        self.assertEqual(script.requests[0].context["new_paths"], ["helpers.py"])
