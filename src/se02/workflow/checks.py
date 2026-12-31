"""Optional, ordered local checks for the reviewer role."""

from collections.abc import Callable, Sequence

from se02.agents import Agent, AgentInput
from se02.domain import CodeArtifact, ReviewIssue, ReviewReport, Task, ValidationError


ReviewCheck = Callable[[Task, CodeArtifact], ReviewIssue | None]


def check_python_syntax(task: Task, code: CodeArtifact) -> ReviewIssue | None:
    """Compile the submitted module for diagnostics only. Never run its bytecode."""
    try:
        compile(code.source, f"<v{code.version}.py>", "exec", dont_inherit=True)
    except SyntaxError as exc:
        location = f"第 {exc.lineno} 行" if exc.lineno else "源码"
        return ReviewIssue(
            issue_id="PYTHON_SYNTAX", severity="blocker",
            description=f"{location}存在 Python 语法错误（{exc.msg}）。",
            suggestion="请根据编译器提示修复语法，保留原有功能。",
        )
    return None


class _CheckedReviewer:
    role = "reviewer"

    def __init__(self, reviewer: Agent, checks: tuple[ReviewCheck, ...]):
        self.reviewer = reviewer
        self.checks = checks

    def run(self, context: AgentInput):
        if context.code is None:
            raise ValidationError("reviewer requires code")
        for check in self.checks:
            issue = check(context.task, context.code)
            if issue is None:
                continue
            if not isinstance(issue, ReviewIssue):
                raise ValidationError("review check must return ReviewIssue or None")
            return ReviewReport(
                artifact_version=context.code.version, verdict="fail", issues=(issue,),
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
    return _CheckedReviewer(reviewer, ordered) if ordered else reviewer
