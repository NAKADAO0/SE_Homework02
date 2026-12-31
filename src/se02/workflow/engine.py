"""Bounded orchestration with concurrent read-only reviews and a single journal writer."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from se02.acceptance import Suite
from se02.agents import (Agent, AgentOutput, CodingAgent, RepairAgent, RequirementsAgent,
                         ReviewAgent, ReviewExtension, ReviewRegistry)
from se02.domain import CodeArtifact, ExecutionEvent, ReviewReport, Role, Task, ValidationError
from se02.domain.graph import Choice, Route
from se02.domain.parallel import ReviewPanel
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
                 agents: Mapping[str, Agent | ReviewExtension] | None = None,
                 registry: ReviewRegistry | None = None,
                 on_event: Callable[[ExecutionEvent], None] | None = None,
                 review_checks: Sequence[ReviewCheck] = (),
                 decide: Callable[[ReviewReport, CodeArtifact], Choice] | None = None):
        """Local checks run on every version. A returned issue rejects it before provider review."""
        if not callable(getattr(provider, "complete", None)):
            raise ValidationError("provider must implement complete(request)")
        if on_event is not None and not callable(on_event):
            raise ValidationError("on_event must be callable")
        if decide is not None and not callable(decide):
            raise ValidationError("decide must be callable")
        self.decide = decide
        self.on_event = on_event
        self.root = Path(root)
        self.agents: dict[Role, Agent] = {
            "analyst": RequirementsAgent(provider),
            "coder": CodingAgent(provider),
            "reviewer": ReviewAgent(provider),
            "fixer": RepairAgent(provider),
        }
        extensions = {}
        if agents is not None:
            if not isinstance(agents, Mapping):
                raise ValidationError("agents must be a role-to-agent mapping")
            for role, agent in agents.items():
                if role not in self.agents:
                    extensions[role] = agent
                    continue
                if getattr(agent, "role", None) != role or not callable(getattr(agent, "run", None)):
                    raise ValidationError("Registered agent must implement run and match its role")
                self.agents[role] = agent
        if registry is not None and (extensions or not isinstance(registry, ReviewRegistry)):
            raise ValidationError("Provide review extensions either through agents or a ReviewRegistry")
        self.registry = registry if registry is not None else ReviewRegistry(extensions)
        self.agents["reviewer"] = with_review_checks(self.agents["reviewer"], review_checks)
        # Expose only stable check categories, never callable reprs or local paths.
        self._checks = tuple("python_syntax" if check is check_python_syntax else "custom"
                             for check in review_checks)

    def run(self, task: Task, config: WorkflowConfig | None = None, *,
            initial_code: CodeArtifact | None = None, change_request: str | None = None,
            acceptance: Suite | None = None) -> RunResult:
        if not isinstance(task, Task):
            raise ValidationError("task must be a Task")
        config = WorkflowConfig() if config is None else config
        if not isinstance(config, WorkflowConfig):
            raise ValidationError("config must be WorkflowConfig")
        if initial_code is not None and (not isinstance(initial_code, CodeArtifact) or initial_code.version != 1):
            raise ValidationError("initial_code must be a version 1 CodeArtifact")
        if acceptance is not None and not isinstance(acceptance, Suite):
            raise ValidationError("acceptance must be a Suite")
        plan = RunPlan(entry="upload" if initial_code is not None else "task",
                       max_repairs=config.max_repairs, review_checks=self._checks,
                       parallel_agents=self.registry.select(config.parallel_agents),
                       suite_sha256=acceptance.digest() if acceptance else None,
                       acceptance_engine="bounded-python-v2" if acceptance else "bounded-python-v1",
                       with_analyst=config.with_analyst, graph=config.graph, amended=change_request is not None)
        updated_task = task.amended(change_request) if change_request is not None else None
        return self._execute(task, plan, initial_code, updated_task=updated_task, suite=acceptance)

    def resume(self, directory: str | Path, *, credential: str | None = None,
               expected_task: Task | None = None, expected_plan: RunPlan | None = None,
               expected_update: Task | None = None) -> RunResult:
        """Revalidate and copy prior node outputs into a new run before making another request."""
        from .recovery import load_recovery

        previous, reused = load_recovery(directory, credential=credential, expected_task=expected_task)
        plan = previous.metadata.plan
        if expected_plan and (expected_plan != plan or expected_update != previous.updated_task):
            raise ValidationError("checkpoint inputs changed after validation")
        if plan.review_checks != self._checks:
            raise ValidationError("recovery must retain the original review checks")
        original = previous.versions[0] if plan.entry == "upload" else None
        routes = {event.node: event.decision for event in previous.events if event.phase == "route"}
        return self._execute(previous.task, plan, original, resumed_from=previous.state.run_id, reused=reused,
                             updated_task=previous.updated_task, routes=routes, suite=previous.suite,
                             prior_panels=previous.panels)

    def _execute(self, task: Task, plan: RunPlan, initial_code: CodeArtifact | None, *,
                 resumed_from: str | None = None, reused: Mapping[str, AgentOutput] | None = None,
                 updated_task: Task | None = None, routes: Mapping[str, Route] | None = None,
                 suite: Suite | None = None, prior_panels: tuple[ReviewPanel, ...] = ()) -> RunResult:
        if self.registry.select(tuple(s.role for s in plan.parallel_agents)) != plan.parallel_agents:
            raise ValidationError("Parallel review registration has changed since the checkpoint")
        # Creation errors propagate. No run exists yet to receive a failed snapshot.
        journal = RunJournal(ArtifactStore.create(self.root), self.on_event)
        runner = NodeRunner(task, dict(self.agents), journal, reused=reused or {}, suite=suite,
                            acceptance_engine=plan.acceptance_engine, registry=self.registry,
                            specs=plan.parallel_agents, prior_panels=prior_panels)
        try:
            journal.prepare(task, plan, resumed_from=resumed_from, reused_nodes=tuple(runner.reused),
                            updated_task=updated_task, suite=suite)
            for name in plan.intro:
                if name == "analyst":
                    if updated_task is not None:
                        runner = replace(runner, task=updated_task)
                        journal.task_ref = journal.updated_ref
                    runner = runner.analyze()
                else:
                    initial = code = runner.initial(initial_code)
            previous = prior_evidence = None
            for step in plan.rounds():
                report, evidence = runner.review(step, code, initial)
                action = step.decide(report)
                if plan.graph:
                    routing = dict(behavior_failed=bool(evidence and evidence.status != "passed"),
                                   behavior_change=evidence.change_since(prior_evidence) if evidence else None)
                    route = (routes or {}).get(step.review_node) or plan.graph.route(report, previous, **routing)
                    if route is None:
                        # Without an interactive handler, never assume consent to another model call.
                        choice = self.decide(report, code) if self.decide else "manual"
                        route = plan.graph.route(report, previous, choice=choice, **routing)
                        if route is None:
                            raise ValidationError("A decision is required to continue")
                    journal.route(step.version, route)
                    action = route.action
                previous, prior_evidence = report, evidence
                if action == "repair":
                    code = runner.repair(step, code, report)
                    continue
                if action == "succeeded" and step.repair_node:
                    journal.skip(step.repair_node, code.version, "本次审查已通过，无需继续修复")
                return journal.finish(action)
            raise ValidationError("review plan ended without a terminal decision")
        except Exception as exc:
            return journal.fail(exc)
