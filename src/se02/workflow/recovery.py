"""Rebuild completed nodes from validated records, retaining the original task and budget."""

from pathlib import Path

from se02.agents import AgentOutput
from se02.application import check_input
from se02.domain import Task, ValidationError
from se02.inspection.archive import RunArchive, inspect_checkpoint


def _check_data(value, credential):
    if isinstance(value, str):
        check_input(value, credential, "checkpoint")
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_data(key, credential)
            _check_data(item, credential)
    elif isinstance(value, list):
        for item in value:
            _check_data(item, credential)


def load_recovery(directory: str | Path, *, credential: str | None,
                  expected_task: Task | None) -> tuple[RunArchive, dict[str, AgentOutput]]:
    record = inspect_checkpoint(directory)
    if expected_task is not None and record.task != expected_task:
        raise ValidationError("checkpoint belongs to a different task")
    _check_data(record.task.to_dict(), credential)
    if record.updated_task:
        _check_data(record.updated_task.to_dict(), credential)
    if record.suite is not None:
        _check_data(record.suite.to_dict(), credential)
    available = {}
    if record.criteria:
        available["analyst"] = record.criteria
    for code in record.versions:
        if code.version == 1:
            initial = "upload" if record.metadata.plan.entry == "upload" else "coder"
            available[initial] = code
        else:
            available[f"repair_{code.version - 1}"] = record.fixes[code.version - 2]
    for panel in record.panels:
        _check_data(panel.to_dict(), credential)
    original = (tuple(panel.reviewer for panel in record.panels)
                or tuple(check.reviewer for check in record.evidence) or record.reviews)
    for report in original:
        available[f"review_{report.artifact_version - 1}"] = report

    # A partial write is not a completed node. Only inputs in the validated prefix are reusable.
    reused = {}
    for event in record.events:
        if event.phase != "node" or event.status != "completed":
            continue
        if event.node not in available:
            raise ValidationError("completed node has no reusable output")
        value = available[event.node]
        _check_data(value.to_dict(), credential)
        reused[event.node] = value
    return record, reused
