"""Deterministic sum-task fixtures, not a general code generator/reviewer."""

import json
from typing import Literal

from se02.domain import CodeArtifact, FixResult, ProviderError, ReviewIssue, ReviewReport, ValidationError
from .base import ProviderRequest

Scenario = Literal["direct_pass", "repair_pass", "always_reject", "call_failure"]
GOOD_CODE = "def total(values):\n    return sum(values)\n"
BAD_CODE = "def total(values):\n    return sum(values) if values else None\n"


class MockProvider:
    """Pure request-based fixtures: no global counters, network calls or retries."""

    def __init__(self, scenario: Scenario = "direct_pass"):
        if scenario not in ("direct_pass", "repair_pass", "always_reject", "call_failure"):
            raise ValidationError("unknown mock scenario")
        self.scenario = scenario

    def complete(self, request: ProviderRequest) -> str:
        if not isinstance(request, ProviderRequest):
            raise ValidationError("expected ProviderRequest")
        if self.scenario == "call_failure":
            raise ProviderError("Injected offline mock call failure", retryable=False)
        if request.role == "coder":
            result = CodeArtifact(
                artifact_id="mock-v1", version=1,
                source=GOOD_CODE if self.scenario == "direct_pass" else BAD_CODE,
                explanation=f"针对任务 {request.task.task_id} 生成的初始代码（离线演示样例）",
            )
        elif request.role == "reviewer":
            rejected = self.scenario == "always_reject" or request.code.source != GOOD_CODE
            issues = (ReviewIssue(issue_id="EMPTY_SUM", severity="major",
                                  description="空列表输入时返回了 None，未按要求返回 0。",
                                  suggestion="直接使用 return sum(values)，空输入时默认返回 0。"),) if rejected else ()
            result = ReviewReport(artifact_version=request.code.version,
                                  verdict="fail" if rejected else "pass", issues=issues,
                                  summary="本次审查未通过：空输入边界返回值不符合要求，需要修复。" if rejected else "本次审查通过：代码逻辑简洁正确，空输入边界处理符合要求。")
        else:
            rejected_again = self.scenario == "always_reject"
            next_version = request.code.version + 1
            note = ("保留原始缺陷，演示修复次数用尽时如何退出。" if rejected_again
                    else "直接调用 sum(values)，空列表的结果为 0。")
            result = FixResult(
                code_artifact=CodeArtifact(
                    artifact_id=f"mock-v{next_version}", version=next_version,
                    parent_version=request.code.version,
                    source=BAD_CODE if rejected_again else GOOD_CODE,
                    explanation=note,
                ),
                changes={issue.issue_id: note for issue in request.review.issues},
            )
            result.validate_for(request.code, request.review)
        return json.dumps(result.to_dict(), ensure_ascii=False, allow_nan=False)
