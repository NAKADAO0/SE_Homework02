"""Bounded project collaboration with explicit data handoffs and a local veto."""

from copy import deepcopy
from dataclasses import dataclass
import time

from se02.domain import ProviderError, ValidationError
from se02.providers.telemetry import attempt_scope
from .acceptance import ProjectSuite
from .agents import ProjectAnalyst, ProjectCoder, ProjectFixer, ProjectReviewer
from .changes import checked_text
from .checks import inspect_sources
from .review import review_project
from .trace import IssueLedger, link_summary, locations, requirements


@dataclass
class ProjectResult:
    status: str
    summary: str
    changes: dict
    reasons: dict
    steps: list
    repairs: int


class ProjectWorkflow:
    def __init__(self, provider, *, secret=None):
        self.secret = secret
        self.analyst = ProjectAnalyst(provider, secret)
        self.coder = ProjectCoder(provider, secret)
        self.reviewer = ProjectReviewer(provider, secret)
        self.fixer = ProjectFixer(provider, secret)

    def run(self, task, scope, *, additions=(), max_repairs=1, progress=None, acceptance=None):
        checked_text(task, secret=self.secret, limit=6000)
        if type(max_repairs) is not int or not 0 <= max_repairs <= 2:
            raise ValidationError("最多可安排 0 至 2 次返工。")
        suite = ProjectSuite.parse(acceptance, scope, self.secret) if acceptance is not None else None
        context = dict(task=task, files=dict(scope), new_paths=list(additions))
        steps, reasons, repairs = [], {}, 0

        def publish():
            if progress is not None:
                progress(deepcopy(steps))

        def ask(agent):
            step = dict(role=agent.role, status="running", summary="", items=[], usage=[])
            steps.append(step)
            publish()
            start = time.monotonic()

            def record(event):
                if event.usage and event.status == "completed":
                    step["usage"].append(event.usage.to_dict())

            try:
                with attempt_scope(record):
                    return agent.run(context)
            except (ValidationError, ProviderError) as error:
                step.update(status="failed", summary=str(error) if isinstance(error, ValidationError)
                            else "模型请求失败，请检查服务配置后重试。")
                publish()
                raise
            finally:
                step["elapsed_ms"] = round((time.monotonic() - start) * 1000)

        def finish(status, summary, items, **extra):
            steps[-1].update(status=status, summary=summary, items=items, **extra)
            publish()

        def result(status, summary):
            changed = {p: text for p, text in context["files"].items() if text != scope[p]}
            return ProjectResult(status, summary, changed, {p: reasons[p] for p in changed}, steps, repairs)

        baseline = inspect_sources(scope)
        context["dependencies"] = link_summary(baseline.links)
        plan = context["plan"] = ask(self.analyst)
        rules = context["requirements"] = requirements(plan)
        ledger = IssueLedger(rules)
        finish("done", plan["summary"], plan["steps"], requirements=rules, dependencies=context["dependencies"])
        planned = {item["path"] for item in plan["steps"]}
        while True:
            prior = [item["id"] for item in ledger.open]
            try:
                files, summary, notes = ask(self.coder if repairs == 0 else self.fixer)
                missing = planned - {p for p, text in files.items() if text != scope[p]}
                if missing:
                    raise ValidationError("仍需修改计划内文件 " + "、".join(sorted(missing))[:600])
            except ValidationError as error:
                # The batch was never installed. A retry sees the previous consistent snapshot.
                issues, _ = ledger.update([dict(source="patch", kind="invalid", reason=str(error),
                                                severity="blocker")])
                finish("revise", str(error), issues, addresses=prior)
                summary = "本批修改未能完整应用。"
            else:
                edits = [locations(context["files"][p], files[p], p, rules) | dict(action=note)
                         for p, note in notes.items()]
                context["files"] = files
                context.pop("issues", None)
                reasons.update(notes)
                finish("done", summary, edits, addresses=prior)
                context["originals"] = {p: scope[p] for p, text in files.items() if text != scope[p]}
                inspection = review_project(scope, files, baseline, suite, lambda: ask(self.reviewer), ledger)
                issues = inspection["items"]
                summary = inspection["summary"]
                finish(**inspection)
                if not issues:
                    return result("succeeded", summary)
            if repairs >= max_repairs:
                return result("needs_attention", summary)
            repairs += 1
            context["issues"] = ledger.handoff()
