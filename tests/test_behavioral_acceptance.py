"""Independent, data-only test inputs are never executable Python snippets."""

import json
from unittest import TestCase

from se02.acceptance import Suite, evaluate
from se02.domain import ValidationError


def suite(name, rows, **options):
    return Suite.parse(json.dumps({
        "function": name,
        "cases": [{"id": f"C{i}", "args": [arg], "expected": expected}
                  for i, (arg, expected) in enumerate(rows, 1)],
        **options,
    }))


class CaseFileTests(TestCase):
    def test_round_trip_is_canonical_and_values_are_isolated(self):
        plan = suite("total", [([], 0), ([-3, 5], 2)])
        obj = plan.to_dict()
        self.assertTrue(obj["preserve_args"])
        self.assertEqual(Suite.parse(json.dumps(obj, indent=2)), plan)
        obj["cases"][1]["args"][0].clear()
        self.assertNotEqual(obj, plan.to_dict())
        self.assertNotEqual(plan.digest(), Suite.parse(json.dumps(obj)).digest())

    def test_rejects_bad_schema_duplicate_keys_and_resource_overflows(self):
        case = {"id": "edge", "args": [[]], "expected": 0}
        good = {"function": "total", "cases": [case]}
        for bad in [None, [], {}, {**good, "function": "x.y"}, {**good, "function": "while"},
                    {**good, "function": "__import__"}, {**good, "command": "ignored"},
                    {**good, "cases": []}, {**good, "cases": [case, case]},
                    {**good, "cases": [{**case, "id": str(i)} for i in range(25)]},
                    {**good, "preserve_args": 1}, {**good, "new_result": "yes"},
                    *[{**good, "cases": [{**case, **invalid}]} for invalid in (
                        {"code": "oops"}, {"args": "[]"}, {"args": [[[]]]}, {"args": [0]*5},
                        {"args": [[1]*257]}, {"expected": [None, {}]}, {"expected": 1.2},
                        {"expected": 2**64}, {"expected": float("inf")}, {"id": "../"} )]]:
            with self.subTest(bad=str(bad)[:70]), self.assertRaises(ValidationError):
                Suite.parse(json.dumps(bad))
        for raw in ['{"function":"a","function":"b","cases":[{"id":"x","args":[],"expected":2}]}',
                    " " * 16385, "[" * 1100, "{}", '{"expected":NaN}', "\ud800"]:
            with self.assertRaises(ValidationError):
                Suite.parse(raw)


class BehaviorTests(TestCase):
    def check(self, source, plan, *statuses):
        results = evaluate(source, plan)
        self.assertEqual(tuple(case.status for case in results), statuses, results)
        return results

    def test_negative_empty_and_wrong_return_type(self):
        plan = suite("total", [([], 0), ([-3, 5], 2), ([-9], -9)])
        results = self.check("def total(values):\n return sum(values) if values else None",
                             plan, "failed", "passed", "passed")
        self.assertEqual(results[0].actual_json, "null")
        self.check("def total(x: list[int]) -> int:\n return sum(x)", plan, *["passed"]*3)
        self.check("def total(x): return False", suite("total", [([], 0)]), "failed")
        self.check("def total(x): return [True]", suite("total", [([], [1])]), "failed")

    def test_first_vs_last_tie_and_reversed_slice(self):
        plan = suite("peak_index", [([], -1), ([-9, -1], 1), ([4, 1, 4], 2)])
        self.check("""def peak_index(values):
    if not values:
        return -1
    best = 0
    for i, value in enumerate(values):
        if value > values[best]:
            best = i
    return best
""", plan, "passed", "passed", "failed")
        self.check("""def peak_index(values):
    if not values: return -1
    return len(values) - 1 - values[::-1].index(max(values))
""", plan, *["passed"]*3)

    def test_list_set_dict_and_loop(self):
        plan = suite("distinct", [([], []), ([2, 1, 2, -3], [2, 1, -3])], new_result=True)
        for source in ["""def distinct(values):
    seen = set()
    result = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result
""", "def distinct(values): return list(dict.fromkeys(values))"]:
            self.check(source, plan, "passed", "passed")
        self.check("def distinct(values): return sorted(set(values))", plan, "passed", "failed")

    def test_balanced_pairs_and_multiple_arguments(self):
        plan = suite("balanced", [("a{[]}", True), ("(]", False), ("", True)])
        self.check("""def balanced(text):
    pairs = {')': '(', ']': '[', '}': '{'}
    stack = []
    for c in text:
        if c in '([{':
            stack.append(c)
        elif c in pairs and (not stack or stack.pop() != pairs[c]):
            return False
    return not stack
""", plan, *["passed"]*3)
        many = Suite.parse('{"function":"f","cases":[{"id":"A","args":[2,5],"expected":10}]}')
        self.check("def f(x,y): return x*y", many, "passed")

    def test_detects_argument_writes_even_when_undone_and_new_result_aliases(self):
        plan = suite("f", [([2, 1], [2, 1])])
        code = "def f(x):\n y=x\n y.reverse()\n y.reverse()\n return x"
        result = self.check(code, plan, "failed")
        self.assertEqual(result[0].reason, "mutation")
        self.check(code, suite("f", [([2, 1], [2, 1])], preserve_args=False), "passed")
        self.check("def f(x): return x", suite("f", [([], [])], new_result=True), "failed")
        self.check("def f(x): return x[:]", suite("f", [([], [])], new_result=True), "passed")

    def test_unavailable_features_and_illegal_modules_fail_closed(self):
        plan = suite("f", [([3], 3)])
        for src in ["import os\ndef f(x): return 3", "def not_f(x): return 3",
                    "def f(x): return x.__class__", "def f(x): return open('example')",
                    "def f(x):\n if False: print(1)\n return 3", "def f(x): return f(x)",
                    "def f(x) -> print('oops'): return 3", "@decorated\ndef f(x): return 3",
                    "def f(x): return 3\nf([])", "def f(x): return 3\ndef f(x): return 3",
                    "def f(x): return 3**10000", "def f(x): return 3\n" + "#" * 18000]:
            with self.subTest(src=src[:80]):
                self.check(src, plan, "blocked")

    def test_nontermination_and_oversized_values_are_bounded(self):
        plan = suite("f", [([1], 1)])
        for body in ["while True: pass", "for i in range(10**8): pass",
                     "for i in range(9999999): pass", "while x: x.append(1)",
                     "x.append(x)\n return 1", "return 2 * 'x'", "return 10 * [0]",
                     "return 9223372036854775807 + 1"]:
            with self.subTest(body=body):
                self.check("def f(x):\n " + body, plan, "blocked")
        self.check("def f(x):\n return x[0]", suite("f", [([], 0), ([1], 1)]), "error", "passed")
