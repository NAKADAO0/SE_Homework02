"""Build the browser view after the run has stopped changing."""

from difflib import unified_diff

from se02.domain import ValidationError
from se02.inspection import inspect_run
from se02.inspection.summary import behavior, parallel, summarize
from .designer import job_plan


def public_event(event):
    data = event.to_dict()
    if data["status"] == "failed":
        data["detail"] = "Request or workflow step failed."
    return data


def _diff(versions):
    if len(versions) < 2:
        return ""
    first, last = versions[0], versions[-1]
    # Normalize line endings for display only. Downloads return the exact persisted bytes.
    return "\n".join(unified_diff(
        first.source.splitlines(), last.source.splitlines(),
        fromfile=f"v{first.version}.py", tofile=f"v{last.version}.py", lineterm="",
    ))


def completed_view(folder, job):
    record = inspect_run(folder)
    state, task = record.state, record.task
    if (state.run_id != job["core_run_id"] or state.status != job["status"]
            or state.current_node != job["current_node"] or state.repair_count != job["repair_count"]
            or state.repair_count > job["max_repairs"]):
        raise ValidationError("UI job does not match stored state")
    recovery = job.get("recovery", {})
    if recovery and (not record.metadata or record.metadata.resumed_from != recovery["run"]):
        raise ValidationError("Recovery source does not match the stored job")
    if task and (task.task_id != recovery.get("task", job.get("comparison", job["id"])) or task.description != job["task"]):
        raise ValidationError("UI job does not match stored task")
    uploaded = "uploaded_source" in job
    if record.metadata:
        plan = job_plan(job)
        update = task.amended(job["change_request"]) if plan.amended and task else None
        if plan != record.metadata.plan or record.updated_task != update:
            raise ValidationError("Stored plan does not match job")
    elif "graph" in job or "acceptance" in job:
        raise ValidationError("Designed job has no execution plan")
    if record.versions:
        first = next(event.node for event in record.events if event.node != "analyst")
        if (first == "upload") != uploaded:
            raise ValidationError("Entry and event history differ")
        if uploaded and record.versions[0].source != job["uploaded_source"]:
            raise ValidationError("Uploaded bytes differ from the original version")
    summary = summarize(record)
    reviews = [review.to_dict() for review in record.reviews]
    current = reviews[-1] if reviews and len(reviews) == len(record.versions) else None
    return {
        "inspection": summary,
        "panels": [parallel(record, i, details=True) for i in range(len(record.panels))],
        "behavior": [{**behavior(record, i, show_cases=True), "reviewer_summary": check.reviewer.summary}
                     for i, check in enumerate(record.evidence)],
        "criteria": record.criteria.to_dict() if record.criteria else None,
        "plan": summary["plan"],
        "workflow_version": summary["workflow_version"],
        "versions": [{"version": code.version, "source": code.source} for code in record.versions],
        "reviews": reviews,
        "review": current,
        "fixes": [{"version": fix.code_artifact.version, "changes": dict(fix.changes)}
                  for fix in record.fixes],
        "messages": [{"sender": item.sender, "receiver": item.receiver, "kind": item.kind,
                      "payload_ref": item.payload_ref} for item in record.messages],
        "events": [public_event(event) for event in record.events],
        "diff": _diff(record.versions),
    }
