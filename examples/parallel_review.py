"""Register an extra review agent, bind it to a graph and inspect the joined result."""

import ast
from pathlib import Path

from se02.acceptance import Suite
from se02.agents import ReviewRegistry
from se02.application import DEMO_TASK
from se02.domain import ReviewIssue, Task
from se02.domain.graph import template
from se02.domain.parallel import AgentSpec, Findings, ReviewInput
from se02.inspection import inspect_run
from se02.providers import MockProvider
from se02.workflow import Workflow, WorkflowConfig


class DefaultsAgent:
    role = "defaults"
    spec = AgentSpec(role=role, label="默认参数检查", description="检查函数是否在多次调用间共用可变默认参数。")

    def run(self, ctx: ReviewInput) -> Findings:
        try:
            tree = ast.parse(ctx.code.source.removeprefix("\ufeff"))
        except (SyntaxError, ValueError, RecursionError):
            return ctx.result(self.role, "当前源码无法解析，未检查默认参数。")
        lines = sorted({value.lineno for fn in ast.walk(tree)
                        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                        for value in [*fn.args.defaults, *fn.args.kw_defaults]
                        if isinstance(value, (ast.List, ast.Dict, ast.Set))})
        if not lines:
            return ctx.result(self.role, "未发现可变字面量默认参数。")
        issue = ReviewIssue(issue_id="MUTABLE", severity="major",
                            description=f"第 {lines[0]} 行的可变默认值会跨调用共享。",
                            suggestion="确认是否需要共享状态。需要独立状态时在函数内部创建容器。")
        return ctx.result(self.role, "发现可变默认参数，请核对跨调用状态。", lines=lines[:32], issues=(issue,))


def main():
    registry = ReviewRegistry({"defaults": DefaultsAgent()})
    flow = Workflow(MockProvider("repair_pass"), registry=registry)
    config = WorkflowConfig.from_graph(template(
        limit=2, rule="progress", parallel_agents=("signature", "complexity", "defaults")))
    suite = Suite.parse((Path(__file__).parent / "acceptance/sum.json").read_text("utf-8"))
    result = flow.run(Task(task_id="total", description=DEMO_TASK), config, acceptance=suite)
    archive = inspect_run(result.run_dir)
    for panel, check in zip(archive.panels, archive.evidence, strict=True):
        print(f"v{panel.reviewer.artifact_version}  {check.passed}/{len(check.results)}")
        for item in panel.findings:
            print(f"  {item.role}  {item.summary}")
    print(result.run_dir)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
