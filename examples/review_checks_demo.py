"""Offline example: check total() locally before asking the mock reviewer."""

import ast

from se02.domain import CodeArtifact, ReviewIssue, Task
from se02.providers import MockProvider
from se02.workflow import Workflow, check_python_syntax


def check_total(task: Task, code: CodeArtifact) -> ReviewIssue | None:
    """Flag the sample's explicit 'return ... if values else None' pattern."""
    if task.task_id != "sum":
        return None
    for node in ast.walk(ast.parse(code.source)):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.IfExp):
            fallback = node.value.orelse
            if isinstance(fallback, ast.Constant) and fallback.value is None:
                return ReviewIssue(
                    issue_id="SUM_RETURNS_NONE", severity="major",
                    description=f"第 {node.lineno} 行的条件表达式可能返回 None。",
                    suggestion="空列表也应返回整数。可以直接返回 sum(values)。",
                )
    return None


def show(event):
    if event.status == "completed":
        print(f"[{event.node}] {event.detail}")


if __name__ == "__main__":
    workflow = Workflow(MockProvider("repair_pass"), root="runs/review-checks",
                        review_checks=(check_python_syntax, check_total), on_event=show)
    result = workflow.run(Task(task_id="sum", description="实现 total(values)，空列表返回 0。"))
    print(result.state.status, result.run_dir)
    raise SystemExit(result.exit_code)
