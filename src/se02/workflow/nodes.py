"""One node at a time: construct inputs, invoke the role and save validated output."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Literal, overload

from se02.acceptance.evidence import Evidence, Suite
from se02.agents import Agent, AgentInput, AgentOutput
from se02.agents.base import validate_output
from se02.domain import AcceptancePlan, CodeArtifact, FixResult, ReviewReport, Role, Task, ValidationError
from se02.domain.plan import ReviewRound
from se02.providers.telemetry import attempt_scope
from .journal import RunJournal


@dataclass(frozen=True)
class NodeRunner:
    task: Task
    agents: Mapping[Role, Agent]
    journal: RunJournal
    criteria: AcceptancePlan | None = None
    suite: Suite | None = None
    acceptance_engine: str = "bounded-python-v2"
    reused: Mapping[str, AgentOutput] = field(default_factory=dict)

    @overload
    def _invoke(self, role: Literal["analyst"], context: AgentInput) -> AcceptancePlan: ...

    @overload
    def _invoke(self, role: Literal["coder"], context: AgentInput) -> CodeArtifact: ...

    @overload
    def _invoke(self, role: Literal["reviewer"], context: AgentInput) -> ReviewReport: ...

    @overload
    def _invoke(self, role: Literal["fixer"], context: AgentInput, *, repair_count: int) -> FixResult: ...

    def _invoke(self, role: Role, context: AgentInput, *, repair_count: int | None = None) -> AgentOutput:
        version = context.code.version if context.code else None
        if self.criteria is not None:
            self.journal.send("analyst", role, "criteria", self.journal.criteria_ref)
            context = replace(context, criteria=self.criteria)
        if self.suite is not None and role in ("coder", "fixer"):
            context = replace(context, bounded_python=True)
        self.journal.start(version, repair_count=repair_count)
        if self.journal.node in self.reused:
            output = self.reused[self.journal.node]
        else:
            with attempt_scope(self.journal.attempt):
                output = self.agents[role].run(context)
        # Custom agents have to honor the same role and version constraints.
        validate_output(role, output, context)
        return output

    def analyze(self) -> "NodeRunner":
        self.journal.select("analyst")
        self.journal.send("user", "analyst", "task", self.journal.task_ref)
        criteria = self._invoke("analyst", AgentInput(task=self.task))
        self.journal.save_criteria(criteria)
        self.journal.complete(None, f"已为 {criteria.function_name} 确定 {len(criteria.cases)} 条验收用例。")
        return replace(self, criteria=criteria)

    def initial(self, uploaded: CodeArtifact | None) -> CodeArtifact:
        if uploaded is not None:
            self.journal.select("upload")
            self.journal.start(uploaded.version)
            self.journal.save_initial(uploaded)
            self.journal.complete(1, "已保存上传的源码为初始版本（v1）")
            return uploaded

        self.journal.select("coder")
        self.journal.send("user", "coder", "task", self.journal.task_ref)
        code = self._invoke("coder", AgentInput(task=self.task))
        self.journal.save_initial(code)
        self.journal.complete(code.version, f"已生成初始代码（版本 v{code.version}）：{code.explanation}")
        return code

    def _deliver(self, receiver: Role, step: ReviewRound, code: CodeArtifact) -> None:
        if code.version != step.version:
            raise ValidationError("code version does not match the current round")
        self.journal.send("workflow", receiver, "task", self.journal.task_ref)
        self.journal.send(step.sender, receiver, "code", self.journal.code_ref)

    def review(self, step: ReviewRound, code: CodeArtifact) -> tuple[ReviewReport, Evidence | None]:
        self.journal.select(step.review_node)
        self._deliver("reviewer", step, code)
        report = self._invoke("reviewer", AgentInput(task=self.task, code=code))
        if self.criteria is not None:
            # The workflow binds the report to exactly what was sent, independently of model output.
            report = replace(report, criteria_sha256=self.criteria.digest())
        evidence = (Evidence.collect(code, self.suite, report, engine=self.acceptance_engine)
                    if self.suite else None)
        if evidence is not None:
            report = evidence.decision()
        self.journal.save_review(report, code, step.version - 1, evidence=evidence)
        verdict = "审查通过" if report.verdict == "pass" else f"审查未通过（发现 {len(report.issues)} 项问题）"
        self.journal.complete(code.version, f"本次审查结论【{verdict}】：{report.summary}")
        return report, evidence

    def repair(self, step: ReviewRound, code: CodeArtifact, report: ReviewReport) -> CodeArtifact:
        if step.repair_node is None or step.decide(report) != "repair":
            raise ValidationError("repair requires a rejected version and an available slot")
        self.journal.select(step.repair_node)
        self._deliver("fixer", step, code)
        self.journal.send("reviewer", "fixer", "review", self.journal.review_ref)
        context = AgentInput(task=self.task, code=code, review=report)
        fixed = self._invoke("fixer", context, repair_count=step.version)
        self.journal.save_fix(fixed, code, report)
        output = fixed.code_artifact
        self.journal.complete(output.version, f"已完成代码修复（生成版本 v{output.version}）：{output.explanation}")
        return output
