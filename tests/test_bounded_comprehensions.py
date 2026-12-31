"""Comprehensions share the same step, data and mutation limits as statements."""

from contextlib import redirect_stdout
import io
import json
import tempfile
from pathlib import Path
import unittest

from se02.acceptance import Suite, evaluate


class ComprehensionTests(unittest.TestCase):
    def observe(self, expr, arg, expected, *, before="", engine="bounded-python-v2"):
        data = {"function": "f", "cases": [{"id": "sample", "args": [arg], "expected": expected}]}
        program = f"def f(xs):\n    {before}\n    return {expr}\n"
        return evaluate(program, Suite.parse(json.dumps(data)), engine=engine)[0]

    def test_equivalent_sums_and_legacy_evidence(self):
        suite = Suite.parse((Path(__file__).resolve().parents[1] / "examples/acceptance/sum.json").read_text("utf8"))
        for expr in ("sum(values)", "sum([x for x in values])", "sum(x for x in values)"):
            source = f"def total(values): return {expr}"
            results = evaluate(source, suite)
            self.assertEqual([x.status for x in results], ["passed"] * 6)
        self.assertEqual(self.observe("sum(x for x in xs)", [3], 3, engine="bounded-python-v1").reason,
                         "unsupported")

    def test_standalone_check_works_without_a_model_or_run_directory(self):
        from se02.cli import main
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "draft.py"
            suite = Path(__file__).resolve().parents[1] / "examples/acceptance/sum.json"
            for expr, code, count in (("sum(x for x in values)", 0, 6), ("0", 3, 2), ("open('x')", 3, 0)):
                source.write_text(f"def total(values): return {expr}", encoding="utf-8")
                output = io.StringIO()
                with redirect_stdout(output):
                    result = main(["check", "--source", str(source), "--acceptance", str(suite), "--json"])
                self.assertEqual(result, code)
                data = json.loads(output.getvalue())
                self.assertEqual((data["passed"], data["total"]), (count, 6))
                self.assertEqual(len(data["results"]), 6)
                self.assertNotIn("actual_json", output.getvalue())
                self.assertEqual(list(Path(folder).iterdir()), [source])

    def test_scope_and_filters(self):
        for expr, expected in (
            ("[x*x for x in xs if x > 0 if x != 1]", [4, 9]),
            ("sorted({x for x in xs if x > 0})", [1, 2, 3]),
            ("{x: i for i, x in enumerate(xs)}[1]", 4),
            ("[x+y for x in xs if x > 1 for y in range(x)]", [2, 3, 3, 4, 5]),
            ("[sum(y for y in range(x)) for x in xs]", [0, 0, 1, 3, 0]),
            ("list(x for x in reversed(xs))", [1, 3, 2, -1, 1]),
            ("sum([x for x in xs]) + x", 17),
            ("sum(xs for xs in xs)", 6),
            ("max(x for x in xs if x < 2)", 1),
            ("min(x for x in xs)", -1),
            ("sorted(set(x for x in xs))", [-1, 1, 2, 3]),
        ):
            with self.subTest(expr=expr):
                result = self.observe(expr, [1, -1, 2, 3, 1], expected, before="x = 11")
                self.assertEqual(result.status, "passed", result)

    def test_generator_consumers_short_circuit_and_restore_scope(self):
        for expr in ["any(1 // x for x in xs) and x == 9", "not all(x == 0 and 1 // x for x in xs)"]:
            self.assertEqual(self.observe(expr, [1, 0], True, before="x = 9").status, "passed")
        self.assertEqual(self.observe("any([1 // x for x in xs])", [1, 0], True).reason, "runtime")

    def test_budgets_and_mutation_still_apply(self):
        for expr in ["[1 for x in xs for y in xs]", "sum(1 for x in xs for y in xs if False)",
                     "sum(1 for x in range(9999999))"]:
            with self.subTest(expr=expr):
                self.assertEqual(self.observe(expr, list(range(100)), 0).reason, "limit")
        self.assertEqual(self.observe("[xs.pop() for _ in range(1)]", [1], [1]).reason, "mutation")

    def test_no_external_calls_async_arbitrary_targets_or_escaping_iterators(self):
        for expr in ["(x for x in xs)", "[x async for x in xs]", "sum(open('z') for x in xs)",
                     "[x.__class__ for x in xs]", "[0 for xs[0] in xs]", "[x for len in xs]",
                     "[x for x in xs if (y := x)]", "len(x for x in xs)", "[xs for x in xs]"]:
            with self.subTest(expr=expr):
                self.assertEqual(self.observe(expr, [1], 0).status, "blocked")
