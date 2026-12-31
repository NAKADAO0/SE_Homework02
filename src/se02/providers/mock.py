"""Deterministic sum-task fixtures, not a general code generator/reviewer."""

import json
from typing import Literal, get_args

from se02.domain import (AcceptanceCase, AcceptancePlan, CaseAssessment, CodeArtifact, FixResult,
                         ProviderError, ReviewIssue, ReviewReport, ValidationError)
from .base import ProviderRequest

Scenario = Literal["direct_pass", "repair_pass", "always_reject", "call_failure", "repair_failure"]
SCENARIOS = get_args(Scenario)
GOOD_CODE = "def total(values):\n    return sum(values)\n"
BAD_CODE = "def total(values):\n    return sum(values) if values else None\n"


def _sum_plan(task_id: str) -> AcceptancePlan:
    return AcceptancePlan(task_id=task_id, function_name="total", cases=(
        AcceptanceCase(case_id="MIXED", kind="normal", example="total([3, -1, 4])", expected="6"),
        AcceptanceCase(case_id="EMPTY", kind="boundary", example="total([])", expected="0"),
        AcceptanceCase(case_id="NEGATIVE", kind="boundary", example="total([-2, -3])", expected="-5"),
    ))


def _sum_assessments(request, rejected):
    if request.criteria is None:
        return ()
    if request.criteria != _sum_plan(request.task.task_id):
        raise ValidationError("offline example expects the built-in sum cases")
    outcomes = {"MIXED": "三个数相加得到 6。", "NEGATIVE": "两个负数相加得到 -5。",
                "EMPTY": "空列表进入 else 分支，返回 None。" if rejected else "sum 对空列表返回 0。"}
    results = []
    for case in request.criteria.cases:
        missed = rejected and case.case_id == "EMPTY"
        results.append(CaseAssessment(case_id=case.case_id, status="missed" if missed else "met",
                                      line=2, reason=outcomes[case.case_id],
                                      issue_id="EMPTY_SUM" if missed else None))
    return tuple(results)


class MockProvider:
    """Pure request-based fixtures: no global counters, network calls or retries."""

    def __init__(self, scenario: Scenario = "direct_pass"):
        if scenario not in SCENARIOS:
            raise ValidationError("unknown mock scenario")
        self.scenario = scenario

    def complete(self, request: ProviderRequest) -> str:
        if not isinstance(request, ProviderRequest):
            raise ValidationError("expected ProviderRequest")
        if self.scenario == "call_failure" or (self.scenario == "repair_failure" and request.role == "fixer"):
            raise ProviderError("Injected offline mock call failure", retryable=False)
        if request.role == "analyst":
            result = _sum_plan(request.task.task_id)
        elif request.role == "coder":
            result = CodeArtifact(
                artifact_id="mock-v1", version=1,
                source=GOOD_CODE if self.scenario == "direct_pass" else BAD_CODE,
                explanation=f"针对任务 {request.task.task_id} 生成的初始代码（离线演示样例）",
            )
        elif request.role == "reviewer":
            if request.criteria is not None:
                # Match only known code in the offline scenario. Never infer results for new submissions.
                source = request.code.source.removeprefix("\ufeff").replace("\r\n", "\n").rstrip()
                if source not in {GOOD_CODE.rstrip(), BAD_CODE.rstrip()}:
                    raise ValidationError("offline cases only cover the supplied sum examples")
                rejected = source == BAD_CODE.rstrip()
            else:
                rejected = self.scenario == "always_reject" or request.code.source != GOOD_CODE
            issues = (ReviewIssue(issue_id="EMPTY_SUM", severity="major",
                                  description="空列表输入时返回了 None，未按要求返回 0。",
                                  suggestion="直接使用 return sum(values)，空输入时默认返回 0。"),) if rejected else ()
            result = ReviewReport(artifact_version=request.code.version,
                                  verdict="fail" if rejected else "pass", issues=issues,
                                  assessments=_sum_assessments(request, rejected),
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
