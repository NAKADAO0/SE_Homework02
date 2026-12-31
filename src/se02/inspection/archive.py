"""Reconcile the state index, versioned artifacts, messages and events."""

from dataclasses import dataclass
from pathlib import Path

from se02.acceptance.evidence import Evidence, Suite
from se02.acceptance.suite import encode
from se02.domain import (AcceptancePlan, CodeArtifact, ExecutionEvent, FixResult, Message, ReviewReport,
                         RunState, Task, ValidationError)
from se02.domain.parallel import ReviewInput, ReviewPanel
from se02.domain.plan import RunMetadata
from se02.storage.reader import RunReader
from .timeline import validate_timeline


@dataclass(frozen=True, slots=True)
class RunArchive:
    """Full local view. Consumers must select public fields before presenting it."""

    state: RunState
    metadata: RunMetadata | None
    task: Task | None
    versions: tuple[CodeArtifact, ...]
    reviews: tuple[ReviewReport, ...]
    fixes: tuple[FixResult, ...]
    messages: tuple[Message, ...]
    events: tuple[ExecutionEvent, ...]
    criteria: AcceptancePlan | None = None
    updated_task: Task | None = None
    suite: Suite | None = None
    evidence: tuple[Evidence, ...] = ()
    panels: tuple[ReviewPanel, ...] = ()


def _messages(reader, state):
    rows = reader.records("messages.jsonl") if reader.exists("messages.jsonl") else []
    if len(rows) != len(state.message_refs) or len(set(state.message_refs)) != len(rows):
        raise ValidationError("Message index does not match the journal")
    messages = []
    for row, ref in zip(rows, state.message_refs):
        item = Message.from_dict(row)
        name = f"messages/{item.message_id}.json"
        if item.run_id != state.run_id or name != ref or item.payload_ref not in state.artifact_refs:
            raise ValidationError("Unexpected message owner or reference")
        document = reader.document(name)
        if document != row or Message.from_dict(document) != item:
            raise ValidationError("Message document and journal differ")
        messages.append(item)
    return tuple(messages)


def _observations(reader, ref, suite, artifact, criteria):
    evidence = Evidence.from_dict(reader.document(ref))
    evidence.reviewer.validate_criteria(artifact, criteria)
    if criteria and evidence.reviewer.criteria_sha256 != criteria.digest():
        raise ValidationError("reviewer lacks the original criteria digest")
    expected = Evidence.collect(artifact, suite, evidence.reviewer, engine=evidence.engine)
    if evidence != expected:
        raise ValidationError("Independent results do not match the saved function and cases")
    return evidence


def _verified_panel(reader, ref, plan, ctx, evidence):
    # Rebuild the saved join from data only. Inspection must never load extension code.
    panel = ReviewPanel.from_dict(reader.document(ref))
    expected = ReviewPanel.collect(ctx, plan.parallel_agents, plan.suite_sha256, panel.reviewer,
                                   panel.findings, panel.spans)
    if panel != expected or (evidence and evidence.reviewer != panel.reviewer):
        raise ValidationError("Parallel review does not match the saved inputs and observations")
    return panel


def _outputs(reader, state, criteria, late_analysis, suite, plan, task):
    refs = state.artifact_refs
    known = ["task.json", "run.json", "acceptance.json", "task_update.json"]
    if not late_analysis:
        known.append("criteria.json")
    versions, reports, fixes, evidence, panels = [], [], [], [], []
    parallel = bool(plan and (plan.parallel_agents or plan.acceptance_engine == "bounded-python-v2"))
    for version in (1, 2, 3):
        path, meta = f"code/v{version}.py", f"code/v{version}.json"
        review = f"reviews/review_{version - 1}.json"
        fix = f"fixes/fix_v{version}.json"
        known.extend([path, meta])
        if version == 1 and late_analysis:
            known.append("criteria.json")
        if version > 1:
            known.append(fix)
        check = f"checks/v{version}.json"
        panel_ref = f"parallel/v{version}.json"
        known.extend([check, panel_ref, review])
        if (panel_ref in refs) != (parallel and review in refs):
            raise ValidationError("Missing or orphaned parallel review")
        if (check in refs) != (suite is not None and review in refs):
            raise ValidationError("Missing or orphaned functional results")
        if path not in refs:
            if meta in refs or review in refs or fix in refs:
                raise ValidationError("Orphaned version metadata, review or fix")
            continue
        if version != len(versions) + 1 or meta not in refs:
            raise ValidationError("Missing version or code descriptor")
        artifact = CodeArtifact.from_dict(reader.document(meta))
        if artifact.version != version or reader.read(path) != artifact.source.encode("utf-8"):
            raise ValidationError("Source and recorded version do not match")
        if version > 1:
            if len(reports) != version - 1 or fix not in refs:
                raise ValidationError("New version lacks its preceding review or fix")
            change = FixResult.from_dict(reader.document(fix))
            change.validate_for(versions[-1], reports[-1])
            if change.code_artifact != artifact:
                raise ValidationError("Fix does not describe the published code")
            fixes.append(change)
        versions.append(artifact)
        if review in refs:
            report = ReviewReport.from_dict(reader.document(review))
            report.validate_criteria(artifact, criteria)
            if criteria is not None and report.criteria_sha256 != criteria.digest():
                raise ValidationError("review lacks the original acceptance digest")
            observed = _observations(reader, check, suite, artifact, criteria) if suite else None
            if observed:
                evidence.append(observed)
            expected = observed.decision() if observed else report
            if parallel:
                ctx = ReviewInput(task=task, initial=versions[0], code=artifact, criteria=criteria)
                panel = _verified_panel(reader, panel_ref, plan, ctx, observed)
                panels.append(panel)
                expected = panel.decision(expected if observed else panel.reviewer)
            if expected != report:
                raise ValidationError("Saved review differs from the combined decision")
            reports.append(report)
    # Never open an arbitrary reference supplied by state.json.
    if tuple(name for name in known if reader.exists(name)) != refs:
        raise ValidationError("Artifact index does not match the published files")
    return tuple(versions), tuple(reports), tuple(fixes), tuple(evidence), tuple(panels)


def _validate_outcome(record: RunArchive):
    state, metadata = record.state, record.metadata
    if metadata:
        if metadata.run_id != state.run_id or state.repair_count > metadata.plan.max_repairs:
            raise ValidationError("Run metadata or repair budget is inconsistent")
    if state.status in {"running", "failed"}:
        if state.repair_count not in (len(record.fixes), len(record.fixes) + 1):
            raise ValidationError("Invalid repair count for failed run")
        return
    if (not record.versions or len(record.reviews) != len(record.versions)
            or state.repair_count != len(record.fixes)):
        raise ValidationError("Incomplete final version or repair count")
    verdict = record.reviews[-1].verdict
    if ((state.status == "succeeded") != (verdict == "pass")
            or state.current_node != f"review_{state.repair_count}"):
        raise ValidationError("Terminal state does not match the final review")
    if (state.status == "needs_attention" and metadata and not metadata.plan.graph
            and state.repair_count != metadata.plan.max_repairs):
        raise ValidationError("Repair budget was not exhausted")


def inspect_run(directory: str | Path) -> RunArchive:
    """Only completed or failed runs can be inspected for delivery."""
    return _load(directory, recovery=False)


def inspect_checkpoint(directory: str | Path) -> RunArchive:
    """Load a verified prefix for an explicit restart. Never treat it as a final result."""
    record = _load(directory, recovery=True)
    if not record.task or not record.metadata or record.state.current_node == "setup":
        raise ValidationError("a recovery checkpoint needs the task and run configuration")
    if record.metadata.plan.entry == "upload" and not record.versions:
        raise ValidationError("the original upload was not saved")
    if "custom" in record.metadata.plan.review_checks:
        raise ValidationError("custom review checks cannot be reconstructed")
    return record


def _load(directory: str | Path, *, recovery: bool) -> RunArchive:
    reader = RunReader(directory)
    state = RunState.from_dict(reader.document("state.json"))
    allowed = {"failed", "running"} if recovery else {"succeeded", "needs_attention", "failed"}
    if state.run_id != reader.root.name or state.status not in allowed:
        raise ValidationError("unexpected run state or directory identity")
    task = Task.from_dict(reader.document("task.json")) if "task.json" in state.artifact_refs else None
    if task is None and not (state.status == "failed" and state.current_node == "setup"):
        raise ValidationError("Missing task")
    metadata = None
    if "run.json" in state.artifact_refs:
        metadata = RunMetadata.from_dict(reader.document("run.json"))
    plan = metadata.plan if metadata else None
    suite = None
    if "acceptance.json" in state.artifact_refs:
        suite = Suite.parse(encode(reader.document("acceptance.json")))
    if (suite.digest() if suite else None) != (plan.suite_sha256 if plan else None):
        raise ValidationError("Acceptance cases differ from the run plan")
    late = bool(plan and plan.intro[-1] == "analyst")
    updated = None
    if "task_update.json" in state.artifact_refs:
        updated = Task.from_dict(reader.document("task_update.json"))
        if not task or not plan or not plan.amended or updated.task_id != task.task_id:
            raise ValidationError("unexpected task update")
        change = updated.description.removeprefix(task.description + Task.UPDATE_HEADER)
        if task.amended(change) != updated:
            raise ValidationError("updated task must keep the original brief")
    elif plan and plan.amended:
        raise ValidationError("missing task update")
    criteria = None
    if "criteria.json" in state.artifact_refs:
        if not task or not plan or not plan.with_analyst:
            raise ValidationError("unexpected acceptance plan")
        criteria = AcceptancePlan.from_dict(reader.document("criteria.json"))
        criteria.validate_for(task)
    elif plan and plan.with_analyst and not (
            state.status in {"failed", "running"} and state.current_node in {"setup", *plan.intro}):
        raise ValidationError("missing acceptance plan")
    versions, reports, fixes, evidence, panels = _outputs(
        reader, state, criteria, late, suite, plan, updated or task)
    if plan and any(item.engine != plan.acceptance_engine for item in evidence):
        raise ValidationError("Acceptance engine differs from the frozen run plan")
    if plan and plan.with_analyst and criteria is None and (reports or (versions and not late)):
        raise ValidationError("missing analysis before a dependent step")
    if late and criteria and not versions:
        raise ValidationError("late analysis requires an initial version")
    messages = _messages(reader, state)
    events = tuple(ExecutionEvent.from_dict(row) for row in reader.records("events.jsonl"))
    if not events or any(event.run_id != state.run_id for event in events):
        raise ValidationError("Missing events or event from another run")
    record = RunArchive(state, metadata, task, versions, reports, fixes, messages, events, criteria, updated,
                        suite, evidence, panels)
    _validate_outcome(record)
    validate_timeline(record)
    return record
