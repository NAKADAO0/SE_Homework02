"""Optional, ordered local checks for the reviewer role."""

import ast
from collections.abc import Callable, Sequence

from se02.agents import Agent, AgentInput
from se02.domain import CaseAssessment, CodeArtifact, ReviewIssue, ReviewReport, Task, ValidationError


ReviewCheck = Callable[[Task, CodeArtifact], ReviewIssue | None]


def check_python_syntax(task: Task, code: CodeArtifact) -> ReviewIssue | None:
    """Compile the submitted module for diagnostics only. Never run its bytecode."""
    try:
        # A leading UTF-8 signature belongs to the original bytes, not Python syntax.
        compile(code.source.removeprefix("\ufeff"), f"<v{code.version}.py>", "exec", dont_inherit=True)
    except SyntaxError as exc:
        location = f"第 {exc.lineno} 行" if exc.lineno else "源码"
        return ReviewIssue(
            issue_id="PYTHON_SYNTAX", severity="blocker",
            description=f"{location}存在 Python 语法错误（{exc.msg}）。",
            suggestion="请根据编译器提示修复语法，保留原有功能。",
        )
    return None


def _entry_point(context: AgentInput) -> ReviewIssue | None:
    """Check the target definition without importing or calling the submission."""
    problem = check_python_syntax(context.task, context.code)
    if problem is not None:
        return problem
    name = context.criteria.function_name
    tree = ast.parse(context.code.source.removeprefix("\ufeff"))
    if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
               for node in tree.body):
        return ReviewIssue(issue_id="MISSING_ENTRY_POINT", severity="blocker",
                           description=f"未找到验收要求中的顶层函数 {name}。",
                           suggestion=f"保留已有功能并提供 {name} 函数。")
    return None


class _CheckedReviewer:
    role = "reviewer"

    def __init__(self, reviewer: Agent, checks: tuple[ReviewCheck, ...]):
        self.reviewer = reviewer
        self.checks = checks

    def run(self, context: AgentInput):
        if context.code is None:
            raise ValidationError("reviewer requires code")
        issue = _entry_point(context) if context.criteria else None
        for check in self.checks:
            if issue is not None:
                break
            if context.criteria and check is check_python_syntax:
                continue
            issue = check(context.task, context.code)
        if issue is not None:
            if not isinstance(issue, ReviewIssue):
                raise ValidationError("review check must return ReviewIssue or None")
            cases = context.criteria.cases if context.criteria else ()
            blocked = tuple(CaseAssessment(case_id=case.case_id, status="blocked",
                                           issue_id=issue.issue_id, reason="本地检查未通过，尚无法核对行为。")
                            for case in cases)
            return ReviewReport(
                artifact_version=context.code.version, verdict="fail", issues=(issue,), assessments=blocked,
                summary=f"本地检查未通过（{issue.issue_id}）。{issue.description}",
            )
        return self.reviewer.run(context)


def with_review_checks(reviewer: Agent, checks: Sequence[ReviewCheck]) -> Agent:
    """The first issue rejects this version. Clean versions still need the reviewer."""
    if not isinstance(checks, Sequence) or isinstance(checks, (str, bytes)):
        raise ValidationError("review_checks must be an ordered sequence")
    ordered = tuple(checks)
    if not all(callable(check) for check in ordered):
        raise ValidationError("each review check must be callable")
    return _CheckedReviewer(reviewer, ordered)
