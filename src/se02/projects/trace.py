"""Host-derived links and line numbers for a project run. No model-supplied diffs."""

import ast
from pathlib import PurePosixPath

from .changes import file_delta


def requirements(plan):
    # Responses from earlier providers may only describe a per-file plan.
    rows = plan.get("requirements") or [dict(rule=s["action"], paths=[s["path"]]) for s in plan["steps"]]
    return [dict(id=f"R{i:02}", **row) for i, row in enumerate(rows, 1)]


def related(rules, *paths):
    return [rule["id"] for rule in rules if not set(rule["paths"]).isdisjoint(paths)]


def link_summary(links):
    """Bound the copy retained in each revision, not the underlying checks."""
    rows = []
    for link in links[:48]:
        rows.append(link | dict(name=link["name"][:128],
                                parameters=[p[:64] for p in link["parameters"][:12]],
                                keywords=[(kw or "**")[:64] for kw in link["keywords"][:12]]))
    return rows


def _spans(lines):
    result = []
    for line in lines:
        if result and line == result[-1][1] + 1:
            result[-1][1] = line
        else:
            result.append([line, line])
    return result


def _parse(path, text):
    if not path.endswith(".py"):
        return None
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return None


def _changed_symbols(tree, ranges):
    if not tree:
        return []
    return [node.name[:128] for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and any(first <= node.end_lineno and last >= node.lineno for first, last in ranges)][:12]


def locations(before, after, path, rules):
    diff = file_delta(before, after)
    whole = diff.get("whole_file", False)
    old = _spans(r["old"] for r in diff["rows"] if r["kind"] == "remove")
    new = _spans(r["new"] for r in diff["rows"] if r["kind"] == "add")
    names = _changed_symbols(_parse(path, after), new)
    if not names and old:
        names = _changed_symbols(_parse(path, before), old)
    return dict(path=path, requirements=related(rules, path), whole_file=whole,
                old_lines=old[:24], new_lines=new[:24], truncated=max(len(new), len(old)) > 24,
                symbols=names)


def _test_path(path):
    p = PurePosixPath(path)
    return (p.suffix == ".py" and (p.stem.startswith("test_") or p.stem.endswith("_test")
                                   or any(s in ("tests", "test") for s in p.parts[:-1])))


def _assertions(path, text):
    tree = _parse(path, text)
    if not tree:
        return 0
    return sum(isinstance(node, ast.Assert) or (isinstance(node, ast.Call)
               and isinstance(node.func, ast.Attribute) and node.func.attr.startswith("assert"))
               for node in ast.walk(tree))


def coverage(original, files):
    """Count visible test references, never infer that a test was run."""
    tests = [dict(path=p, assertions=_assertions(p, text), previous=_assertions(p, original[p]),
                  changed=text != original[p]) for p, text in files.items() if _test_path(p)]
    return dict(tests=tests, changed=sum(t["changed"] for t in tests))


def coverage_links(summary, links, changed):
    test_paths = {t["path"] for t in summary["tests"]}
    direct = sorted({r["target"] for r in links if r["caller"] in test_paths})
    missing = sorted(path for path in changed if path.endswith(".py")
                     and path not in test_paths and path not in direct)
    return summary | dict(direct=direct, no_direct_test=missing)


class IssueLedger:
    """Keep IDs stable when line numbers shift, while retaining distinct occurrences."""
    def __init__(self, rules):
        self.rules = rules
        self.identities = {}
        self.next_id = 1
        self.open = []

    def update(self, findings):
        prior = {row["id"] for row in self.open}
        current, occurrences = [], {}
        findings = list(findings)
        reserved = {r["previous_id"] for r in findings if "previous_id" in r}
        for row in findings:
            key = (row["source"], row["kind"], row.get("path"), row.get("target"), row.get("symbol"),
                   row.get("identity", row["reason"].strip().casefold()))
            occurrence = occurrences.get(key, 0)
            occurrences[key] = occurrence + 1
            ident = row.get("previous_id") or self.identities.get((key, occurrence))
            if not ident or ("previous_id" not in row and ident in reserved):
                ident = f"I{self.next_id:03}"
                self.next_id += 1
            self.identities[key, occurrence] = ident
            reserved.add(ident)
            refs = related(self.rules, row.get("path"), row.get("target"), *row.get("affected", ()))
            clean = {k: v for k, v in row.items() if k != "identity"}
            current.append(clean | dict(id=ident, requirements=refs))
        self.open = current
        return current, sorted(prior - {row["id"] for row in current})

    def reject_patch(self, reason, needs_scope):
        # No candidate was installed, so existing findings cannot be resolved yet.
        unresolved = [row for row in self.open if row["source"] != "patch"]
        self.update([dict(source="patch", kind="invalid", severity="blocker",
                          reason=reason, needs_scope=needs_scope)])
        self.open = unresolved + self.open
        return self.open

    def handoff(self, *, review=False):
        """Only the minimum triage data goes to the fixer. Private cases stay local."""
        allowed = ("id", "path", "reason", "severity", "line", "source", "requirements")
        return [{k: issue[k] for k in allowed if issue.get(k) is not None} for issue in self.open
                if not review or issue["source"] == "reviewer"]


def rule_results(rules, changed, issues, evidence):
    states = []
    for rule in rules:
        addresses = [r["id"] for r in issues if rule["id"] in r["requirements"]]
        cases = [c["id"] for c in evidence["cases"]
                 if any(v["path"] in rule["paths"] for v in c["calls"])]
        state = "pending" if addresses else "verified" if cases else "reviewed"
        states.append(dict(id=rule["id"], rule=rule["rule"], state=state, cases=cases,
                           changed=[p for p in rule["paths"] if p in changed], issues=addresses))
    return states
