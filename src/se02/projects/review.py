"""Join independent assessments of the same immutable candidate in a fixed order."""

from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

from .acceptance import evaluate_project, private_findings, snapshot_digest
from .checks import inspect_candidate
from .trace import coverage, coverage_links, link_summary, rule_results


def _collect(original, files, baseline, suite, reviewer, first, targets):
    start = perf_counter()

    def measured(name, action, *args, **kwargs):
        begin = perf_counter()
        result = action(*args, **kwargs)
        end = perf_counter()
        return result, dict(name=name, start_ms=round((begin - start) * 1000, 2),
                            end_ms=round((end - start) * 1000, 2))

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="project-review") as pool:
        ordered = {p: files[p] for p in targets} | files
        source = pool.submit(measured, "integration", inspect_candidate, original, ordered, baseline)
        tests = pool.submit(measured, "coverage", coverage, original, files)
        cases = pool.submit(measured, "acceptance", evaluate_project, files, suite, first=first)
        # Stay on the workflow thread for role events and provider telemetry.
        verdict, model_time = measured("reviewer", reviewer)
        inspected, source_time = source.result()
        refs, test_time = tests.result()
        evidence, case_time = cases.result()
    branches = [model_time | {"status": verdict["verdict"]},
                source_time | {"status": "revise" if inspected.findings else "pass"},
                test_time | {"status": "observed" if refs["tests"] else "not_found"},
                case_time | {"status": evidence["status"]}]
    return verdict, inspected, refs, evidence, branches


def _findings(inspected, verdict, evidence):
    for row in inspected.findings[:20]:
        yield row | dict(source="integration", severity="blocker")
    if len(inspected.findings) > 20:
        yield dict(source="integration", severity="blocker", kind="overflow",
                   reason=f"共发现 {len(inspected.findings)} 个集成问题，仅列出前 20 个。请分批修改。")
    for row in verdict["issues"]:
        yield dict(severity="major", kind="review", source="reviewer") | row
    for issue in private_findings(evidence):
        yield issue | dict(source="acceptance", severity="blocker")


def review_project(original, files, baseline, suite, reviewer, ledger, targets=()):
    prior = ledger.open
    first = [ident for r in prior for ident in r.get("case_ids", ())]
    verdict, inspected, refs, evidence, branches = _collect(
        original, files, baseline, suite, reviewer, first, targets,
    )
    issues, resolved = ledger.update(_findings(inspected, verdict, evidence))
    changed = {p for p in files if files[p] != original[p]}
    trace = dict(source_sha256=snapshot_digest(files), links=link_summary(inspected.links),
                 link_count=len(inspected.links), finding_count=len(inspected.findings),
                 coverage=coverage_links(refs, inspected.links, changed),
                 requirements=rule_results(ledger.rules, changed, issues, evidence))
    summary = verdict["summary"]
    if inspected.findings:
        summary = "本机检查发现跨文件引用或语法问题。"
    if evidence["status"] in ("failed", "blocked"):
        summary = f"独立业务验收通过 {evidence['passed']}/{evidence['total']} 项。"
    # Include callers and callees from both snapshots, even if a call was removed.
    related = set()
    for link in baseline.links + inspected.links:
        pair = {link["caller"], link["target"]}
        if not pair.isdisjoint(targets):
            related.update(pair.difference(targets))
    pending = {r["id"] for r in issues}
    ids = [r["id"] for r in prior]
    recheck = dict(ids=ids, first_cases=first, targets=list(targets), related=sorted(related),
                   open=[ident for ident in ids if ident in pending], total_files=len(files))
    return dict(status="revise" if issues else "pass", summary=summary, items=issues, recheck=recheck,
                resolved=resolved, local=inspected.findings[:20], model_verdict=verdict["verdict"],
                acceptance=evidence, branches=branches, trace=trace)
