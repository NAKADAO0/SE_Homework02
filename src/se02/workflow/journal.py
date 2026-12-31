"""Durable state, artifact references and events for exactly one workflow run."""

from collections.abc import Callable
from dataclasses import replace
from time import perf_counter
from uuid import uuid4

from se02 import __version__
from se02.domain.graph import MESSAGES, Route
from se02.domain.plan import RunMetadata, RunPlan
from se02.acceptance.evidence import Evidence, Suite
from se02.domain.parallel import ReviewPanel
from se02.domain import (AcceptancePlan, CodeArtifact, ExecutionEvent, FixResult, Message, ReviewReport,
                         RunState, Task, ValidationError)
from se02.providers.telemetry import ProviderAttempt
from se02.storage import ArtifactStore
from .models import RunResult


class RunJournal:
    """Publish a node's completion only after its outputs and messages are readable."""

    def __init__(self, store: ArtifactStore, on_event: Callable[[ExecutionEvent], None] | None = None):
        self.store = store
        self.on_event = on_event
        self.state = RunState(run_id=store.run_id)
        self.node = "setup"
        self._started = perf_counter()
        self._artifacts: list[str] = []
        self._messages: list[str] = []
        self.task_ref: str | None = None
        self.updated_ref: str | None = None
        self.criteria_ref: str | None = None
        self.code_ref: str | None = None
        self.review_ref: str | None = None

    def _snapshot(self, state: RunState) -> RunState:
        return replace(state, artifact_refs=tuple(self._artifacts), message_refs=tuple(self._messages))

    def _save(self, state: RunState) -> None:
        candidate = self._snapshot(state)
        self.store.save_state(candidate)
        self.state = candidate

    def prepare(self, task: Task, plan: RunPlan, *, resumed_from: str | None = None,
                reused_nodes: tuple[str, ...] = (), updated_task: Task | None = None,
                suite: Suite | None = None) -> None:
        self.task_ref = self.store.save_task(task)
        self._artifacts.append(self.task_ref)
        metadata = RunMetadata(run_id=self.store.run_id, workflow_version=__version__, plan=plan,
                               resumed_from=resumed_from, reused_nodes=reused_nodes)
        self._artifacts.append(self.store.save_run_metadata(metadata))
        if suite is not None:
            self._artifacts.append(self.store.save_suite(suite))
        if updated_task:
            self.updated_ref = self.store.save_task_update(updated_task)
            self._artifacts.append(self.updated_ref)
        self._save(self.state)

    def select(self, node: str) -> None:
        # Set the failure location before writing the messages that feed this node.
        self.node = node
        self._started = perf_counter()

    def send(self, sender: str, receiver: str, kind: str, ref: str | None) -> None:
        if ref not in self._artifacts:
            raise ValidationError("a message must refer to an artifact saved by this run")
        message = Message(message_id=uuid4().hex, run_id=self.store.run_id,
                          sender=sender, receiver=receiver, kind=kind, payload_ref=ref)
        self._messages.append(self.store.append_message(message))

    def _emit(self, event: ExecutionEvent) -> None:
        self.store.append_event(event)
        if self.on_event is not None:
            self.on_event(event)

    def _node_event(self, status: str, version: int | None = None, detail: str | None = None) -> None:
        self._emit(ExecutionEvent(
            run_id=self.store.run_id, node=self.node, status=status,
            artifact_version=version, elapsed_ms=(perf_counter() - self._started) * 1000,
            detail=detail,
        ))

    def attempt(self, event: ProviderAttempt) -> None:
        self._emit(ExecutionEvent(
            run_id=self.store.run_id, node=self.node, status=event.status, phase="provider",
            attempt=event.attempt, elapsed_ms=event.elapsed_ms, detail=event.detail, usage=event.usage,
        ))

    def start(self, version: int | None = None, *, repair_count: int | None = None) -> None:
        candidate = self.state
        if candidate.status == "pending":
            candidate = candidate.transition("running", current_node=self.node)
        else:
            candidate = replace(candidate, current_node=self.node)
        if repair_count is not None:
            candidate = replace(candidate, repair_count=repair_count)
        self._save(candidate)
        self._node_event("running", version)

    def save_criteria(self, criteria: AcceptancePlan) -> None:
        self.criteria_ref = self.store.save_criteria(criteria)
        self._artifacts.append(self.criteria_ref)

    def save_initial(self, code: CodeArtifact) -> None:
        self.code_ref = self.store.save_code(code)
        self._artifacts.extend((self.code_ref, f"code/v{code.version}.json"))

    def save_review(self, report: ReviewReport, code: CodeArtifact, index: int, *,
                    evidence: Evidence | None = None, panel: ReviewPanel | None = None) -> None:
        if evidence is not None:
            self._artifacts.append(self.store.save_evidence(evidence))
        if panel is not None:
            self._artifacts.append(self.store.save_panel(panel))
        self.review_ref = self.store.save_review(report, code, review_index=index)
        self._artifacts.append(self.review_ref)
        self.send("reviewer", "workflow", "review", self.review_ref)

    def save_fix(self, result: FixResult, previous: CodeArtifact, report: ReviewReport) -> None:
        fix_ref = self.store.save_fix(result, previous, report)
        version = result.code_artifact.version
        self.code_ref = f"code/v{version}.py"
        self.review_ref = None  # The previous verdict does not cover this version.
        self._artifacts.extend((self.code_ref, f"code/v{version}.json", fix_ref))
        self.send("fixer", "workflow", "fix", fix_ref)

    def complete(self, version: int | None, detail: str) -> None:
        self._save(self.state)
        self._node_event("completed", version, detail)

    def route(self, version: int, decision: Route) -> None:
        self._emit(ExecutionEvent(run_id=self.store.run_id, node=self.node, phase="route",
                                  status="completed", artifact_version=version, decision=decision,
                                  detail=MESSAGES[decision.reason]))

    def skip(self, node: str, version: int, reason: str) -> None:
        self._emit(ExecutionEvent(run_id=self.store.run_id, node=node, status="skipped",
                                  artifact_version=version, detail=reason))

    def _result(self, persistence_errors: tuple[str, ...] = ()) -> RunResult:
        return RunResult(state=self.state, run_dir=str(self.store.run_dir), final_code_ref=self.code_ref,
                         final_review_ref=self.review_ref, persistence_errors=persistence_errors)

    def finish(self, status: str) -> RunResult:
        self._save(self.state.transition(status, current_node=self.node))
        return self._result()

    def fail(self, cause: Exception) -> RunResult:
        error = f"{type(cause).__name__}: {cause}"
        errors = []
        try:
            self._node_event("failed", detail=error)
        except Exception as exc:
            errors.append(f"failed event: {type(exc).__name__}: {exc}")
        failed = self.state.transition("failed", current_node=self.node, error=error)
        self.state = self._snapshot(failed)
        try:
            self.store.save_state(self.state)
        except Exception as exc:
            # The caller still needs a non-success result if storage itself failed.
            errors.append(f"failed snapshot: {type(exc).__name__}: {exc}")
        return self._result(tuple(errors))
