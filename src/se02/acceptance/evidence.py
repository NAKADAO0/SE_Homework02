"""Bind per-version observations to the original review and a frozen case file."""

from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Literal

from se02.domain import CodeArtifact, ReviewIssue, ReviewReport
from se02.domain.base import Contract
from se02.domain.graph import BehaviorChange
from . import CaseResult, Suite, evaluate

_REASONS = {
    "mismatch": "返回值或类型不符", "mutation": "写入了输入列表", "alias": "结果复用了输入列表",
    "runtime": "求值时发生错误", "unsupported": "存在不支持的语法、操作或入口",
    "limit": "超过求值上限", "syntax": "语法无效",
}


def compare_failures(before, now) -> BehaviorChange | None:
    """Compare failed case IDs and (status, reason) pairs from the same frozen cases."""
    if not before and not now:
        return None
    if before == now:
        return "stalled"

    def obstacles(items):
        # Prefer fewer failures, then fewer blocked cases and runtime errors.
        statuses = [status for status, _ in items.values()]
        return len(items), statuses.count("blocked"), statuses.count("error")

    old, new = obstacles(before), obstacles(now)
    if new == old:
        return "changed"
    return "improved" if new < old else "regressed"


@dataclass(frozen=True, kw_only=True)
class Evidence(Contract):
    reviewer: ReviewReport
    source_sha256: str
    suite_sha256: str
    results: tuple[CaseResult, ...]
    engine: Literal["bounded-python-v1", "bounded-python-v2"] = "bounded-python-v2"

    @classmethod
    def collect(cls, code: CodeArtifact, suite: Suite, reviewer: ReviewReport, *,
                engine="bounded-python-v2", results: tuple[CaseResult, ...] | None = None) -> "Evidence":
        reviewer.validate_for(code)
        if results is None:
            results = evaluate(code.source, suite, engine=engine)
        if not results or [r.case_id for r in results] != [c["id"] for c in suite.to_dict()["cases"]]:
            raise ValueError("Functional results do not cover the frozen suite")
        return cls(reviewer=reviewer, source_sha256=sha256(code.source.encode("utf-8")).hexdigest(),
                   suite_sha256=suite.digest(), results=results, engine=engine)

    @property
    def passed(self) -> int:
        return sum(item.status == "passed" for item in self.results)

    @property
    def status(self) -> str:
        if any(case.status in {"failed", "error"} for case in self.results):
            return "failed"
        return "passed" if self.passed == len(self.results) else "blocked"

    def change_since(self, prior: "Evidence | None") -> BehaviorChange | None:
        """Compare local evidence before considering model issue IDs. Never expose private cases."""
        if prior is None or self.engine == "bounded-python-v1":
            return None
        if prior.suite_sha256 != self.suite_sha256 or prior.engine != self.engine:
            raise ValueError("Cannot compare observations from different acceptance settings")
        if prior.status == self.status == "passed":
            return None

        def failures(results):
            return {r.case_id: (r.status, r.reason) for r in results if r.status != "passed"}

        before, now = failures(prior.results), failures(self.results)
        return compare_failures(before, now)

    def decision(self) -> ReviewReport:
        """Only aggregate failure categories can reach a fixer. Keep private cases local."""
        if self.status == "passed":
            return self.reviewer
        problems = dict.fromkeys(_REASONS[r.reason] for r in self.results if r.status != "passed")
        summary = f"独立功能验收通过 {self.passed}/{len(self.results)} 项。" + "、".join(problems) + "。"
        used = {issue.issue_id for issue in self.reviewer.issues}
        number = 1
        while f"BEHAVIOR_{number}" in used:
            number += 1
        issue = ReviewIssue(
            issue_id=f"BEHAVIOR_{number}", severity="blocker", description=summary,
            suggestion="请根据题目复核边界、返回值类型和输入限制。使用单个纯函数、基础运算与循环，避免导入和外部调用。",
        )
        return replace(self.reviewer, verdict="fail", issues=(*self.reviewer.issues, issue),
                       summary=summary + "原审查意见见独立记录。")
