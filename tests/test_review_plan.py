"""Policy tests need no agents, files, network or timers."""

from dataclasses import replace
import unittest

from se02.domain import ReviewIssue, ReviewReport, ValidationError
from se02.workflow import RunPlan


def verdict(version, passing):
    issue = ReviewIssue(issue_id="EMPTY", severity="major", description="empty input",
                        suggestion="return zero")
    return ReviewReport(artifact_version=version, verdict="pass" if passing else "fail",
                        issues=() if passing else (issue,), summary="checked")


class ReviewPlanTests(unittest.TestCase):
    def test_all_budgets_and_possible_first_acceptances(self):
        for entry in ("task", "upload"):
            for budget in (0, 1, 2):
                plan = RunPlan(entry=entry, max_repairs=budget)
                for accepted_version in [None, *range(1, budget + 2)]:
                    with self.subTest(entry=entry, budget=budget, accepted=accepted_version):
                        actions = []
                        for step in plan.rounds():
                            action = step.decide(verdict(step.version, step.version == accepted_version))
                            actions.append(action)
                            if action != "repair":
                                break
                        repairs = budget if accepted_version is None else accepted_version - 1
                        final = "needs_attention" if accepted_version is None else "succeeded"
                        self.assertEqual(actions, ["repair"] * repairs + [final])

    def test_every_round_knows_its_producer_and_code_version(self):
        for entry, first_sender in (("task", "coder"), ("upload", "user")):
            plan = RunPlan(entry=entry, max_repairs=2)
            steps = plan.rounds()
            self.assertEqual([step.sender for step in steps], [first_sender, "fixer", "fixer"])
            self.assertEqual([step.version for step in steps], [1, 2, 3])
            self.assertEqual([step.review_node for step in steps], ["review_0", "review_1", "review_2"])
            self.assertEqual([step.repair_node for step in steps], ["repair_1", "repair_2", None])

    def test_stale_review_can_never_trigger_repair_or_acceptance(self):
        step = RunPlan(entry="upload", max_repairs=1).rounds()[1]
        for passing in (False, True):
            with self.assertRaises(ValidationError):
                step.decide(verdict(1, passing))

    def test_plan_is_strict_and_round_trips(self):
        plan = RunPlan(entry="task", max_repairs=1, review_checks=("python_syntax", "custom"))
        self.assertEqual(RunPlan.from_dict(plan.to_dict()), plan)
        for kwargs in ({"max_repairs": True}, {"max_repairs": 3}, {"entry": "admin"},
                       {"review_checks": ("unregistered",)}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                replace(plan, **kwargs)
