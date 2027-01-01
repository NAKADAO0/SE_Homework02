"""Project contracts compare real return values without executing a submitted module."""

import json
import unittest

from se02.domain import ValidationError
from se02.projects.acceptance import ProjectSuite, evaluate_project

FEES = "shop/shipping.py"
ORDER = "shop/order.py"
SOURCE = {
    FEES: "def fee(amount, *, member):\n    return 0 if member or amount >= 100 else 8\n",
    ORDER: ("from .shipping import fee as shipping\n\n"
            "def total(amount, member=False):\n"
            "    return amount + shipping(amount, member=member)\n"),
    "unused.py": "raise AssertionError('not part of the call chain')\n",
}


def contract(path=ORDER, function="total", cases=None, **extra):
    if cases is None:
        cases = [
            dict(id="low", args=[99], expected=107),
            dict(id="edge", args=[100], expected=100),
            dict(id="vip", args=[12], kwargs={"member": True}, expected=12),
        ]
    return json.dumps({"targets": [dict(path=path, function=function, cases=cases, **extra)]})


def evaluate(files, raw=None):
    return evaluate_project(files, ProjectSuite.parse(raw or contract(), files))


class ProjectAcceptanceTests(unittest.TestCase):
    def test_receives_a_counterexample_even_when_the_interface_is_valid(self):
        good = evaluate(SOURCE)
        self.assertEqual((good["status"], good["passed"], good["total"]), ("passed", 3, 3))
        self.assertEqual([v["actual"] for v in good["cases"]], [107, 100, 12])
        self.assertEqual([v["path"] for v in good["cases"][0]["calls"]], [ORDER, FEES])
        other = SOURCE | {FEES: SOURCE[FEES].replace(">= 100", "> 100")}
        bad = evaluate(other)
        self.assertEqual((bad["passed"], bad["status"]), (2, "failed"))
        self.assertEqual(bad["cases"][1]["actual"], 108)
        self.assertEqual(bad["cases"][1]["reason"], "mismatch")
        self.assertEqual(bad["suite_sha256"], good["suite_sha256"])
        self.assertNotEqual(bad["source_sha256"], good["source_sha256"])

    def test_multiple_targets_defaults_and_nested_imports(self):
        raw = json.loads(contract())
        raw["targets"].append(dict(path=FEES, function="fee", cases=[
            dict(id="direct", args=[], kwargs={"amount": 4, "member": False}, expected=8)]))
        for stmt in ("import shop.shipping as s", "from . import shipping as s"):
            files = SOURCE | {ORDER: stmt + "\ndef total(amount, member=False):\n"
                              "    return amount + s.fee(amount, member=member)\n"}
            self.assertEqual(evaluate(files, json.dumps(raw))["passed"], 4)

    def test_invalid_suite_is_rejected_before_review(self):
        duplicate = json.loads(contract())
        duplicate["targets"] *= 2
        for raw in (None, "", "{}", contract("../order.py"), contract("unused.txt"),
                    contract(function="__import__"), contract(extra=True),
                    contract(cases=[]), contract(cases=[dict(id="a", args=[[]], expected={})]),
                    contract(cases=[dict(id="a", args=[], kwargs={"**": 1}, expected=0)]),
                    contract(cases=[dict(id="a", args=[], expected=0)] * 2),
                    contract().replace('"id":', '"id":"a","id":'), json.dumps(duplicate),
                    contract(cases=[dict(id=str(i), args=[], expected=0) for i in range(25)]),
                    contract() + " " * 17000):
            with self.subTest(value=str(raw)[:80]), self.assertRaises(ValidationError):
                ProjectSuite.parse(raw, SOURCE)
        with self.assertRaises(ValidationError):
            ProjectSuite.parse(contract().replace("vip", "local-secret"), SOURCE, secret="local-secret")

    def test_no_imports_dynamic_calls_or_top_level_side_effects(self):
        for prefix in ("import os\n", "from .missing import calculate\n",
                       "raise AssertionError()\n", "from .shipping import *\n",
                       "def fee(): pass\n", "print('executed')\n"):
            with self.subTest(prefix=prefix):
                report = evaluate(SOURCE | {FEES: prefix + SOURCE[FEES]})
                self.assertEqual(report["status"], "blocked")
        for expr in ("eval('1')", "__import__('os')", "getattr(1, 'real')", "object()", "amount.real"):
            report = evaluate(SOURCE | {FEES: "def fee(amount, *, member):\n    return " + expr})
            self.assertEqual(report["status"], "blocked")

    def test_runtime_and_bounded_rejection_have_different_meanings(self):
        missing = evaluate(SOURCE | {ORDER: SOURCE[ORDER].replace(", member=member", "")})
        self.assertEqual(missing["cases"][0]["reason"], "runtime")
        self.assertEqual(missing["status"], "failed")
        for code in ("while True: pass", "return fee(amount, member=member)", "return 2 ** amount"):
            bad = evaluate(SOURCE | {FEES: "def fee(amount, *, member):\n    " + code})
            self.assertEqual(bad["status"], "blocked")
        self.assertEqual(evaluate(SOURCE | {ORDER: "bad("})["cases"][0]["reason"], "syntax")

    def test_local_helper_constants_and_input_aliases_are_tracked(self):
        raw = contract("a.py", "outer", [dict(id="x", args=[[1]], expected=3)])
        src = "RATE = 2\ndef inner(x): return RATE + x[0]\ndef outer(a): return inner(a)\n"
        self.assertEqual(evaluate({"a.py": src}, raw)["passed"], 1)
        src = src.replace("return RATE + x[0]", "x.append(9); return RATE + x[0]")
        suite = ProjectSuite.parse(raw, {"a.py": src})
        for _ in range(2):
            case = evaluate_project({"a.py": src}, suite)["cases"][0]
            self.assertEqual(case["reason"], "mutation")
            self.assertEqual(case["args"], [[1]])
        raw = contract("a.py", "outer", [dict(id="x", args=[[1]], expected=[1])], new_result=True)
        self.assertEqual(evaluate({"a.py": "def outer(a): return a"}, raw)["cases"][0]["reason"], "alias")

    def test_optional_checks_are_explicit_and_target_must_resolve(self):
        self.assertEqual(evaluate_project(SOURCE, None)["status"], "not_configured")
        self.assertEqual(evaluate(SOURCE, contract(function="wrong"))["status"], "blocked")
        self.assertEqual(evaluate(SOURCE | {FEES: "@staticmethod\n" + SOURCE[FEES]})["status"], "blocked")

    def test_keyword_arguments_and_bool_are_not_implicitly_coerced(self):
        raw = contract("a.py", "f", [dict(id="a", args=[1], expected=1),
                                    dict(id="b", args=[], kwargs={"v": 3}, expected=True)])
        a = evaluate({"a.py": "def f(v): return v > 0"}, raw)
        self.assertEqual([c["status"] for c in a["cases"]], ["failed", "passed"])
