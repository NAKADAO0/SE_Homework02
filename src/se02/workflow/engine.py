"""Sequential orchestration with explicit persistence and bounded repair rounds."""

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from se02.agents import Agent, AgentOutput, CodingAgent, RepairAgent, RequirementsAgent, ReviewAgent
from se02.domain import CodeArtifact, ExecutionEvent, Role, Task, ValidationError
from se02.domain.plan import RunPlan
from se02.providers import Provider
from se02.storage import ArtifactStore
from .checks import ReviewCheck, check_python_syntax, with_review_checks
from .journal import RunJournal
from .models import RunResult, WorkflowConfig
from .nodes import NodeRunner


class Workflow:
    """Reusable composition root; mutable state belongs to each run, not this object."""

    def __init__(self, provider: Provider, *, root: str | Path = "runs",
                 agents: Mapping[Role, Agent] | None = None,
                 on_event: Callable[[ExecutionEvent], None] | None = None,
                 review_checks: Sequence[ReviewCheck] = ()):
        """Local checks run on every version. A returned issue rejects it before provider review."""
        if not callable(getattr(provider, "complete", None)):
            raise ValidationError("provider must implement complete(request)")
        if on_event is not None and not callable(on_event):
            raise ValidationError("on_event must be callable")
        self.on_event = on_event
        self.root = Path(root)
        self.agents: dict[Role, Agent] = {
            "analyst": RequirementsAgent(provider),
            "coder": CodingAgent(provider),
            "reviewer": ReviewAgent(provider),
            "fixer": RepairAgent(provider),
        }
        if agents is not None:
            if not isinstance(agents, Mapping):
                raise ValidationError("agents must be a role-to-agent mapping")
            for role, agent in agents.items():
                if (role not in self.agents or getattr(agent, "role", None) != role
                        or not callable(getattr(agent, "run", None))):
                    raise ValidationError("registered agent must implement run and match a known role")
                self.agents[role] = agent
        self.agents["reviewer"] = with_review_checks(self.agents["reviewer"], review_checks)
        # Expose only stable check categories, never callable reprs or local paths.
        self._checks = tuple("python_syntax" if check is check_python_syntax else "custom"
                             for check in review_checks)

    def run(self, task: Task, config: WorkflowConfig | None = None, *,
            initial_code: CodeArtifact | None = None) -> RunResult:
        if not isinstance(task, Task):
            raise ValidationError("task must be a Task")
        config = WorkflowConfig() if config is None else config
        if not isinstance(config, WorkflowConfig):
            raise ValidationError("config must be WorkflowConfig")
        if initial_code is not None and (not isinstance(initial_code, CodeArtifact) or initial_code.version != 1):
            raise ValidationError("initial_code must be a version 1 CodeArtifact")
        plan = RunPlan(entry="upload" if initial_code is not None else "task",
                       max_repairs=config.max_repairs, review_checks=self._checks,
                       with_analyst=config.with_analyst)
        return self._execute(task, plan, initial_code)

    def resume(self, directory: str | Path, *, credential: str | None = None,
               expected_task: Task | None = None) -> RunResult:
        """Revalidate and copy prior node outputs into a new run before making another request."""
        from .recovery import load_recovery

        previous, reused = load_recovery(directory, credential=credential, expected_task=expected_task)
        plan = previous.metadata.plan
        if plan.review_checks != self._checks:
            raise ValidationError("recovery must retain the original review checks")
        original = previous.versions[0] if plan.entry == "upload" else None
        return self._execute(previous.task, plan, original, resumed_from=previous.state.run_id, reused=reused)

    def _execute(self, task: Task, plan: RunPlan, initial_code: CodeArtifact | None, *,
                 resumed_from: str | None = None, reused: Mapping[str, AgentOutput] | None = None) -> RunResult:
        # Creation errors propagate. No run exists yet to receive a failed snapshot.
        journal = RunJournal(ArtifactStore.create(self.root), self.on_event)
        runner = NodeRunner(task, dict(self.agents), journal, reused=reused or {})
        try:
            journal.prepare(task, plan, resumed_from=resumed_from, reused_nodes=tuple(runner.reused))
            if plan.with_analyst:
                runner = runner.analyze()
            code = runner.initial(initial_code)
            for step in plan.rounds():
                report = runner.review(step, code)
                action = step.decide(report)
                if action == "repair":
                    code = runner.repair(step, code, report)
                    continue
                if action == "succeeded" and step.repair_node:
                    journal.skip(step.repair_node, code.version, "本次审查已通过，无需继续修复")
                return journal.finish(action)
            raise ValidationError("review plan ended without a terminal decision")
        except Exception as exc:
            return journal.fail(exc)
