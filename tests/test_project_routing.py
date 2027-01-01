"""The project router never expands authority or allows an unreviewed release."""

import json
import unittest
from unittest.mock import patch as replace

from se02.domain import ValidationError
from se02.projects.archive import ProjectZip, selection
from se02.projects.example import DEMO_FILES, DEMO_TASK, ExampleProvider, sample, sample_acceptance
from se02.projects.workflow import ProjectWorkflow

from test_project_agents import CLIENT, PASS, PLAN, RATE, SCOPE, TASK, Script, changes, patch


def failure(**extra):
    return dict(verdict="revise", summary="复核单价",
                issues=[dict(path="store.py", reason="单价仍有偏差", line=2, **extra)])


def run(script, **kwargs):
    return ProjectWorkflow(script).run(TASK, SCOPE, **kwargs)


def shop():
    return selection(ProjectZip.read(sample()), list(DEMO_FILES), [])


class ProjectRoutingTests(unittest.TestCase):
    def test_repeated_issues_stop_with_diffs_even_with_budget_left(self):
        fix = patch("store.py", "price", "value")
        again = failure()
        again["issues"][0].update(previous_id="I001", reason="再核对单价")
        script = Script(PLAN, changes(RATE, CLIENT), failure(), changes(fix), again)
        job = run(script, max_repairs=2)
        self.assertEqual(job.status, "needs_attention")
        self.assertEqual(job.repairs, 1)
        self.assertIn("value", job.changes["store.py"])
        first, last = job.steps[2], job.steps[-1]
        self.assertEqual((first["route"]["target"], last["route"]["target"]), ("fixer", "manual"))
        self.assertEqual((last["route"]["reason"], last["route"]["remaining"]), ("repeated", 1))
        self.assertEqual(last["recheck"]["open"], ["I001"])
        self.assertEqual(script.requests[3].context["repair_targets"], ["store.py"])
        self.assertEqual(script.requests[4].context["recheck"][0]["id"], "I001")
        self.assertNotIn("issues", script.requests[4].context)
        self.assertNotIn("repair_targets", script.requests[4].context)
        self.assertEqual(len(script.requests), 5)

    def test_no_unrelated_edits_or_implicit_scope_expansion(self):
        script = Script(PLAN, changes(RATE, CLIENT), failure(),
                        changes(patch("fees.py", "n * unit", "unit * n"), patch("store.py", "price", "value")))
        job = run(script, max_repairs=2, rule="always")
        self.assertEqual(job.status, "needs_attention")
        self.assertEqual(job.steps[-1]["route"]["reason"], "scope")
        self.assertEqual(job.steps[-1]["items"][0]["id"], "I001")
        self.assertIn("price", job.changes["store.py"])
        self.assertIn("n * unit", job.changes["fees.py"])
        self.assertEqual(len(script.requests), 4)

    def test_missing_authority_stops_planning_or_review(self):
        plan = dict(summary="缺少调用入口，请选择入口文件。", steps=[], requirements=[], needs_scope=True)
        for sequence in ((plan,), (PLAN, changes(RATE, CLIENT), failure(needs_scope=True))):
            script = Script(*sequence)
            job = run(script, rule="always", max_repairs=2)
            self.assertEqual(len(sequence), len(script.requests))
            self.assertEqual(job.steps[-1]["route"]["reason"], "scope")
            self.assertEqual(job.status, "needs_attention")
            self.assertTrue(job.steps[-1]["items"])
        with self.assertRaises(ValidationError):
            run(Script(plan | {"steps": PLAN["steps"]}))

    def test_route_rules_apply_to_the_evidence_and_all_repairs_require_review(self):
        for rule, level, permitted in (("major", "major", True), ("blocker", "major", False),
                                       ("blocker", "blocker", True), ("unmet", "blocker", False),
                                       ("always", "minor", True), ("major", "minor", False)):
            with self.subTest(rule=rule, level=level):
                script = Script(PLAN, changes(RATE, CLIENT), failure(severity=level),
                                changes(patch("store.py", "price", "value")), PASS)
                job = run(script, rule=rule)
                self.assertEqual(job.repairs, int(permitted))
                self.assertEqual(job.steps[-1]["role"], "reviewer")
                self.assertEqual(job.steps[-1]["route"]["target"], "done" if permitted else "manual")

    def test_vetoed_cases_are_first_on_recheck_and_never_disclosed(self):
        from se02.projects import acceptance
        order = []
        original = acceptance._evaluate

        def counted(program, target, case):
            order.append(case["id"])
            return original(program, target, case)

        private = json.dumps({"targets": [dict(path="fees.py", function="fee", cases=[
            dict(id="hold_a", args=[0, 2], expected=0),
            dict(id="hold_b", args=[3, 2], expected=6),
            dict(id="hold_c", args=[1, 1], expected=1),
        ])]})
        wrong = patch("fees.py", "fee(n): return n", "fee(n, unit): return n")
        fix = patch("fees.py", "return n", "return n * unit")
        script = Script(PLAN, changes(wrong, CLIENT), PASS, changes(fix), PASS)
        with replace.object(acceptance, "_evaluate", counted):
            job = run(script, rule="unmet", acceptance=private)
        self.assertEqual(order, ["hold_a", "hold_b", "hold_c", "hold_b", "hold_a", "hold_c"])
        self.assertEqual(job.steps[2]["route"]["targets"], ["fees.py"])
        self.assertEqual(job.steps[-1]["recheck"]["first_cases"], ["hold_b"])
        self.assertIn("store.py", job.steps[-1]["recheck"]["related"])
        self.assertEqual([c["id"] for c in job.steps[-1]["acceptance"]["cases"]], order[:3])
        self.assertEqual(job.status, "succeeded")
        self.assertNotIn("hold_", str([r.context for r in script.requests]))

    def test_repeated_private_failure_stops_and_unsupported_goes_to_manual(self):
        bad = patch("fees.py", "fee(n): return n", "fee(n, unit): return 2")
        suite = json.dumps({"targets": [dict(path="fees.py", function="fee",
                                            cases=[dict(id="fee", args=[2, 2], expected=4)])]})
        script = Script(PLAN, changes(bad, CLIENT), PASS, changes(patch("fees.py", "return 2", "return 1")), PASS)
        result = run(script, acceptance=suite, max_repairs=2)
        self.assertEqual(result.steps[-1]["route"]["reason"], "stalled")
        unsupported = patch("fees.py", "fee(n): return n", "fee(n, unit): return sum({n, unit})")
        result = run(Script(PLAN, changes(unsupported, CLIENT), PASS), acceptance=suite, rule="always")
        self.assertEqual(result.steps[-1]["route"]["reason"], "unverifiable")
        self.assertEqual(result.status, "needs_attention")

    def test_blocker_prioritizes_the_caller_and_checks_the_complete_snapshot_afterwards(self):
        result = ProjectWorkflow(ExampleProvider()).run(DEMO_TASK, shop(), acceptance=sample_acceptance())
        self.assertEqual(result.steps[2]["route"]["targets"], ["shop/order.py"])
        last = result.steps[-1]
        self.assertEqual(set(last["recheck"]["related"]), {"shop/shipping.py", "tests/test_order.py"})
        self.assertEqual(set(last["resolved"]), set(last["recheck"]["ids"]))
        self.assertEqual(last["route"]["target"], "done")

    def test_change_request_applies_after_coding_and_invalid_settings_never_spend_a_call(self):
        amendment = "单价改成 3。"
        script = Script(PLAN, changes(RATE, CLIENT), failure(), changes(patch("store.py", "3, 2", "3, 3")), PASS)
        job = run(script, change_request=amendment)
        self.assertTrue(all(amendment not in str(r.context) for r in script.requests[:2]))
        self.assertTrue(all(amendment in r.context["task"] for r in script.requests[2:]))
        self.assertEqual(job.steps[2]["change_request"], amendment)
        self.assertEqual(job.status, "succeeded")
        for options in (dict(rule="mystery"), dict(rule={}), dict(change_request=" ")):
            script = Script()
            with self.assertRaises(ValidationError):
                run(script, **options)
            self.assertEqual(script.requests, [])

    def test_confirmed_callee_defect_does_not_authorize_rewriting_its_caller(self):
        from test_project_acceptance import FEES, ORDER, SOURCE, contract
        files = {p: SOURCE[p].replace(">= 100", ">= 90") for p in (ORDER, FEES)}
        plan = dict(summary="更新运费", steps=[dict(path=FEES, action="满 100 元免邮")])
        wrong = changes(patch(FEES, ">= 90", "> 100"))
        # Reviewers may omit severity (which defaults to major). The location is still precise.
        revise = dict(verdict="revise", summary="退回", issues=[
            dict(path=FEES, reason="100 元边界处理错误")])
        script = Script(plan, wrong, revise, changes(patch(FEES, "> 100", ">= 100")), PASS)
        job = ProjectWorkflow(script).run("满 100 元免邮", files, max_repairs=2, acceptance=contract())
        self.assertEqual(job.steps[2]["route"]["targets"], [FEES])
        self.assertEqual(job.steps[-1]["recheck"]["related"], [ORDER])
        self.assertEqual(job.steps[-1]["recheck"]["targets"], [FEES])
        self.assertEqual(script.requests[3].context["repair_targets"], [FEES])
        self.assertEqual(job.status, "succeeded")

    def test_no_user_decision_can_mutate_a_live_snapshot(self):
        def choose(version, route, files):
            files["fees.py"] = "corrupted"
            route["targets"].append("fees.py")
            return "repair"

        script = Script(PLAN, changes(RATE, CLIENT), failure(), changes(patch("store.py", "price", "value")), PASS)
        job = run(script, rule="ask", decide=choose)
        self.assertEqual(job.steps[2]["route"]["targets"], ["store.py"])
        self.assertIn("n * unit", job.changes["fees.py"])
        self.assertEqual(job.status, "succeeded")

    def test_bad_reference_does_not_close_someone_elses_issue(self):
        for issue in (failure(previous_id="I500"), failure(previous_id=""), failure(needs_scope=1)):
            with self.assertRaises(ValidationError):
                run(Script(PLAN, changes(RATE, CLIENT), issue))
