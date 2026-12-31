"""Fan out from one snapshot. The workflow thread alone invokes the provider and writes logs."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import perf_counter_ns

from se02.acceptance import Suite, evaluate
from se02.acceptance.evidence import Evidence
from se02.agents import ReviewRegistry
from se02.domain import ReviewReport, ValidationError
from se02.domain.parallel import AgentSpec, Findings, ReviewInput, ReviewPanel, ReviewSpan


def _inspect(registry, role, ctx):
    try:
        result = registry.get(role).run(ctx)
        if not isinstance(result, Findings):
            raise ValidationError("expected Findings")
        result.validate_for(ctx, role)
        return result
    except Exception as exc:
        # A local plugin may have put private paths or configuration in its exception.
        raise ValidationError(f"{role}: parallel review failed ({type(exc).__name__})") from None


def review_together(primary: Callable[[], ReviewReport], ctx: ReviewInput, registry: ReviewRegistry,
                    specs: tuple[AgentSpec, ...], suite: Suite | None, engine: str):
    """Gather in configured order even when cheaper branches finish first."""
    if not specs and (suite is None or engine == "bounded-python-v1"):
        report = primary()
        return report, Evidence.collect(ctx.code, suite, report, engine=engine) if suite else None, None

    ready = Event()
    origin = perf_counter_ns()

    def measured(role, action, *args, **kwargs):
        ready.wait()
        start = perf_counter_ns() - origin
        value = action(*args, **kwargs)
        return value, ReviewSpan(role=role, start_ns=start, end_ns=perf_counter_ns() - origin)

    with ThreadPoolExecutor(max_workers=len(specs) + int(suite is not None),
                            thread_name_prefix="se02-review") as pool:
        try:
            tests = (pool.submit(measured, "acceptance", evaluate, ctx.code.source, suite, engine=engine)
                     if suite else None)
            workers = [pool.submit(measured, spec.role, _inspect, registry, spec.role, ctx) for spec in specs]
        finally:
            ready.set()
        report, primary_time = measured("reviewer", primary)
        spans = [primary_time]
        evidence = None
        if tests is not None:
            observed, case_time = tests.result()
            spans.append(case_time)
            evidence = Evidence.collect(ctx.code, suite, report, engine=engine, results=observed)
        findings = []
        for worker in workers:
            result, span = worker.result()
            findings.append(result)
            spans.append(span)
    panel = ReviewPanel.collect(ctx, specs, suite.digest() if suite else None, report,
                                tuple(findings), tuple(spans))
    return report, evidence, panel
