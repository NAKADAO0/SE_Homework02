"""Sequential orchestration with explicit persistence and bounded repair rounds."""

from collections.abc import Mapping, Sequence
from pathlib import Path

from se02.agents import Agent, AgentInput, CodingAgent, RepairAgent, ReviewAgent
from se02.agents.base import validate_output
from se02.domain import CodeArtifact, ReviewReport, Task, ValidationError
from se02.providers import Provider
from se02.providers.telemetry import attempt_scope
from se02.storage import ArtifactStore
from .checks import ReviewCheck, with_review_checks
from .journal import RunJournal
from .models import RunResult, WorkflowConfig


class Workflow:
    """Reusable composition root; mutable state belongs to each run, not this object."""

    def __init__(self, provider: Provider, *, root: str | Path = "runs",
                 agents: Mapping[str, Agent] | None = None, on_event=None,
                 review_checks: Sequence[ReviewCheck] = ()):
        """Local checks run on every version. A returned issue rejects it before provider review."""
        if not callable(getattr(provider, "complete", None)):
            raise ValidationError("provider must implement complete(request)")
        if on_event is not None and not callable(on_event):
            raise ValidationError("on_event must be callable")
        self.on_event = on_event
        self.root = Path(root)
        self.agents = {"coder": CodingAgent(provider), "reviewer": ReviewAgent(provider), "fixer": RepairAgent(provider)}
        if agents is not None:
            if not isinstance(agents, Mapping):
                raise ValidationError("agents must be a role-to-agent mapping")
            for role, agent in agents.items():
                if role not in self.agents or getattr(agent, "role", None) != role or not callable(getattr(agent, "run", None)):
                    raise ValidationError("registered agent must implement run and match a known role")
                self.agents[role] = agent
        self.agents["reviewer"] = with_review_checks(self.agents["reviewer"], review_checks)

    def run(self, task: Task, config: WorkflowConfig | None = None, *, initial_code: CodeArtifact | None = None) -> RunResult:
        if not isinstance(task, Task):
            raise ValidationError("task must be a Task")
        config = WorkflowConfig() if config is None else config
        if not isinstance(config, WorkflowConfig):
            raise ValidationError("config must be WorkflowConfig")
        if initial_code is not None and (not isinstance(initial_code, CodeArtifact) or initial_code.version != 1):
            raise ValidationError("initial_code must be a version 1 CodeArtifact")
        # Creation errors propagate: no run exists in which to record a failure.
        store = ArtifactStore.create(self.root)
        journal = RunJournal(store, self.on_event)
        return _Execution(journal, dict(self.agents), config, task).run(initial_code)


class _Execution:
    def __init__(self, journal: RunJournal, agents: Mapping[str, Agent],
                 config: WorkflowConfig, task: Task):
        self.journal = journal
        self.agents = agents
        self.config = config
        self.task = task

    def _invoke(self, role: str, context: AgentInput, *, repair_count: int | None = None):
        version = context.code.version if context.code else None
        self.journal.start(version, repair_count=repair_count)
        with attempt_scope(self.journal.attempt):
            output = self.agents[role].run(context)
        validate_output(role, output, context)
        return output

    def _prepare(self, initial_code: CodeArtifact | None) -> tuple[CodeArtifact, str]:
        journal = self.journal
        journal.prepare(self.task)
        if initial_code is not None:
            journal.select("upload")
            journal.start(initial_code.version)
            journal.save_initial(initial_code)
            journal.complete(1, "已保存上传的源码为初始版本（v1）")
            return initial_code, "user"

        journal.select("coder")
        journal.send("user", "coder", "task", journal.task_ref)
        code = self._invoke("coder", AgentInput(task=self.task))
        journal.save_initial(code)
        journal.complete(code.version, f"已生成初始代码（版本 v{code.version}）：{code.explanation}")
        return code, "coder"

    def _send_context(self, receiver: str, code_sender: str):
        self.journal.send("workflow", receiver, "task", self.journal.task_ref)
        self.journal.send(code_sender, receiver, "code", self.journal.code_ref)

    def _review(self, code: CodeArtifact, sender: str, index: int) -> ReviewReport:
        self.journal.select(f"review_{index}")
        self._send_context("reviewer", sender)
        report = self._invoke("reviewer", AgentInput(task=self.task, code=code))
        self.journal.save_review(report, code, index)
        verdict = "审查通过" if report.verdict == "pass" else f"审查未通过（发现 {len(report.issues)} 项问题）"
        self.journal.complete(code.version, f"本次审查结论【{verdict}】：{report.summary}")
        return report

    def _repair(self, code: CodeArtifact, sender: str, report: ReviewReport, number: int) -> CodeArtifact:
        self.journal.select(f"repair_{number}")
        self._send_context("fixer", sender)
        self.journal.send("reviewer", "fixer", "review", self.journal.review_ref)
        context = AgentInput(task=self.task, code=code, review=report)
        fixed = self._invoke("fixer", context, repair_count=number)
        self.journal.save_fix(fixed, code, report)
        output = fixed.code_artifact
        self.journal.complete(output.version, f"已完成代码修复（生成版本 v{output.version}）：{output.explanation}")
        return output

    def run(self, initial_code: CodeArtifact | None = None) -> RunResult:
        try:
            code, sender = self._prepare(initial_code)
            for index in range(self.config.max_repairs + 1):
                report = self._review(code, sender, index)
                if report.verdict == "pass":
                    if index < self.config.max_repairs:
                        self.journal.skip(f"repair_{index + 1}", code.version, "本次审查已通过，无需继续修复")
                    return self.journal.finish("succeeded")
                if index == self.config.max_repairs:
                    return self.journal.finish("needs_attention")
                code = self._repair(code, sender, report, index + 1)
                sender = "fixer"
        except Exception as exc:
            return self.journal.fail(exc)
