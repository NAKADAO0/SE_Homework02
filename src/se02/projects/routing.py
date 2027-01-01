"""Choose a bounded next step without changing the user's file selection."""

from copy import deepcopy
from typing import get_args

from se02.acceptance.evidence import compare_failures
from se02.domain import ValidationError
from se02.domain.graph import MESSAGES, Rule, repair_choice
from .changes import checked_text


_NOTES = {
    **MESSAGES,
    "scope": "当前修改范围不足或修复超出授权。请核对文件选择与任务要求。",
    "unverifiable": "部分用例超出本机求值范围。请核对目标、依赖和用例。",
    "overflow": "问题过多，建议缩小任务后分批处理。",
    "awaiting": "等待你决定是否允许一次定向修复。",
}


def validate_options(rule, change_request, secret):
    if rule not in get_args(Rule):
        raise ValidationError("未知的项目分流规则。")
    if change_request is not None:
        checked_text(change_request, limit=3000, secret=secret)


class ScopeError(ValidationError):
    """A proposed repair tried to edit a file outside the authorized targets."""


def _targets(issues, files, fallback):
    targets = set()
    blockers = {r.get("path") for r in issues
                if r["source"] in ("integration", "reviewer") and r["severity"] == "blocker"}
    for issue in issues:
        if issue["source"] == "patch":
            targets.update(fallback)
        elif issue["source"] == "acceptance":
            chain = {issue["path"], *issue["affected"]}
            # Prefer a specifically identified defect over an entire observed call chain.
            targets.update(blockers & chain or chain)
        else:
            targets.add(issue.get("path"))
    return [p for p in files if p in targets]


def failures(evidence):
    return {c["id"]: (c["status"], c["reason"]) for c in evidence["cases"] if c["status"] != "passed"}


class ProjectRouter:
    def __init__(self, rule, limit, decide):
        self.rule = rule
        self.limit = limit
        self.decide = decide
        self.prior_ids = set()
        self.prior_failures = None

    def route(self, step, files, fallback, repairs, publish):
        issues = step["items"]
        ids = [issue["id"] for issue in issues]
        targets = _targets(issues, files, fallback)
        remaining = self.limit - repairs

        def record(target, reason):
            step["route"] = dict(target=target, reason=reason, detail=_NOTES[reason], remaining=remaining,
                                 targets=targets, issue_ids=ids, rule=self.rule)
            publish()
            return target

        if not issues:
            return record("done", "passed")
        if not targets or any(i.get("needs_scope") for i in issues):
            return record("manual", "scope")
        if any(i["kind"] == "overflow" for i in issues):
            return record("manual", "overflow")
        if any(i["source"] == "acceptance" and i["kind"] in ("unsupported", "limit") for i in issues):
            return record("manual", "unverifiable")
        if not remaining:
            return record("manual", "budget")

        current = failures(step["acceptance"]) if "acceptance" in step else self.prior_failures
        change = (compare_failures(self.prior_failures, current)
                  if "acceptance" in step and self.prior_failures is not None else None)
        choice = None
        if self.rule == "ask":
            if not self.decide:
                return record("manual", "timeout")
            record("ask", "awaiting")
            choice = self.decide(repairs + 1, deepcopy(step["route"]), dict(files))
            if choice not in ("repair", "manual", "timeout"):
                raise ValidationError("人工选择无效。")
        repair, reason = repair_choice(
            self.rule, choice=choice, unmet=bool(current), severities={i["severity"] for i in issues},
            repeated=set(ids) == self.prior_ids, behavior_change=change,
        )
        self.prior_ids, self.prior_failures = set(ids), current
        return record("fixer" if repair else "manual", reason)
