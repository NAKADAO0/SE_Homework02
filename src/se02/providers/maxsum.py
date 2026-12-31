"""Deterministic static review of the two supported CSES 1643 classroom submissions."""

import ast
from importlib.resources import files
import json
from textwrap import indent

from se02.domain import CodeArtifact, FixResult, ReviewIssue, ReviewReport, ValidationError
from .base import ProviderRequest


TASK = (
    "CSES 1643 Maximum Subarray Sum。给定至少一个整数，输出连续非空子数组的最大和。"
    "本次使用离线教学规则，静态检查示例源码。"
)
FIXED_BODY = """best = ending = values[0]
for index in range(1, len(values)):
    value = values[index]
    ending = max(value, ending + value)
    best = max(best, ending)
return best
"""
ISSUE = ReviewIssue(
    issue_id="EMPTY_SUBARRAY", severity="major",
    description="[-8, -3, -5] 应选单个元素 -3。按当前递推手算，每步 ending 都被截成 0，返回 0。",
    suggestion="用首元素初始化；从第二项起，在当前项与延长上一段之间取较大值。",
)


def _syntax(source):
    module = ast.parse(source)
    if ast.get_docstring(module) is not None:
        module.body.pop(0)
    return ast.dump(module)


def _fix_solve_body(source):
    module = ast.parse(source)
    function = next(node for node in module.body
                    if isinstance(node, ast.FunctionDef) and node.name == "solve")
    lines = source.splitlines(keepends=True)
    first = function.body[0].lineno - 1
    prefix = lines[first][:len(lines[first]) - len(lines[first].lstrip())]
    lines[first:function.end_lineno] = [indent(FIXED_BODY, prefix)]
    if ast.get_docstring(module) == "Classroom submission v1 for CSES 1643 (intentionally incorrect).":
        doc = module.body[0]
        lines[doc.lineno - 1:doc.end_lineno] = ['"""CSES 1643: maximum nonempty subarray sum."""\n']
    return "".join(lines)


class MaxSumDemoProvider:
    def __init__(self):
        sample = files("se02.examples").joinpath("cses1643_v1.py").read_text(encoding="utf-8")
        self.original = _syntax(sample)
        self.corrected = _syntax(_fix_solve_body(sample))

    def complete(self, request: ProviderRequest) -> str:
        if request.role == "coder":
            raise ValidationError("此演示从用户提交的 v1 开始。")
        code = request.code
        try:
            syntax = _syntax(code.source)
        except (SyntaxError, ValueError):
            syntax = None
        if syntax not in (self.original, self.corrected):
            raise ValidationError("离线规则限于 CSES 1643 配套样例及其修复版，请检查 --source。")
        if request.role == "reviewer":
            passed = syntax == self.corrected
            result = ReviewReport(
                artifact_version=code.version, verdict="pass" if passed else "fail",
                issues=() if passed else (ISSUE,),
                summary=("非空初始化和递推与参考规则一致，[-8, -3, -5] 可取 -3。"
                         if passed else ISSUE.description),
            )
        else:
            if syntax != self.original or tuple(i.issue_id for i in request.review.issues) != (ISSUE.issue_id,):
                raise ValidationError("修复需要对应 EMPTY_SUBARRAY 的初审报告。")
            version = code.version + 1
            result = FixResult(
                code_artifact=CodeArtifact(
                    artifact_id=f"maxsum-v{version}", version=version, parent_version=code.version,
                    source=_fix_solve_body(code.source),
                    explanation="首元素初始化 best 与 ending，后续每一步均保留非空子数组。",
                ),
                changes={ISSUE.issue_id: ISSUE.suggestion},
            )
        return json.dumps(result.to_dict(), ensure_ascii=False)
