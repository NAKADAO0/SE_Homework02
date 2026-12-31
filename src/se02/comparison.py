"""Run a controlled offline experiment over the three supported repair limits."""

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TypeVar
from uuid import uuid4

from .application import DEMO_TASK
from .domain import Task, ValidationError
from .inspection import inspect_run
from .inspection.summary import summarize
from .providers import MockProvider
from .workflow import Workflow, WorkflowConfig

LIMITS = (0, 1, 2)
T = TypeVar("T")


def run_parallel(run_one: Callable[[int], T]) -> tuple[T, ...]:
    """Start independent trials and join in limit order, regardless of completion order."""
    with ThreadPoolExecutor(max_workers=len(LIMITS), thread_name_prefix="se02-compare") as pool:
        return tuple(pool.map(run_one, LIMITS))


def comparison_report(trials: Sequence[dict]) -> dict:
    """Compare only verified initial artifacts. Failed trials never supply a winning limit."""
    ordered = sorted(trials, key=lambda row: row["max_repairs"])
    if (tuple(row["max_repairs"] for row in ordered) != LIMITS
            or len({row["id"] for row in ordered}) != len(LIMITS)):
        raise ValidationError("Comparison requires one independent run per repair limit")
    branches, evidence = [], []
    for trial in ordered:
        summary = trial.get("inspection") or {}
        versions = summary.get("versions", [])
        plan = summary.get("plan") or {}
        limit = trial["max_repairs"]
        status = trial["status"]
        if (status in ("succeeded", "needs_attention") and summary.get("status") == status
                and versions and plan.get("max_repairs") == limit and plan.get("entry") == "task"
                and plan.get("with_analyst", False) == bool(trial.get("criteria"))):
            evidence.append((versions[0]["sha256"], trial.get("criteria")))
        branches.append({
            "id": trial["id"], "max_repairs": limit, "status": status,
            "repair_count": summary.get("repair_count"), "versions": len(versions),
            "messages": summary.get("message_count"), "attempts": summary.get("provider_attempts"),
        })
    comparable = len(evidence) == len(LIMITS) and all(item == evidence[0] for item in evidence)
    passing = [row["max_repairs"] for row in branches if row["status"] == "succeeded"]
    return {
        "branches": branches, "comparable": comparable,
        "minimum_passing_budget": min(passing) if comparable and passing else None,
    }


def compare_demo(root: Path, scenario: str, with_analyst: bool) -> dict:
    task = Task(task_id=uuid4().hex, description=DEMO_TASK)

    def trial(limit):
        result = Workflow(MockProvider(scenario), root=root).run(
            task, WorkflowConfig(max_repairs=limit, with_analyst=with_analyst),
        )
        if not result.run_dir or result.persistence_errors:
            raise ValidationError("Comparison could not persist a trial")
        record = inspect_run(result.run_dir)
        return {
            "id": record.state.run_id, "run_dir": str(result.run_dir), "max_repairs": limit,
            "inspection": summarize(record), "status": record.state.status,
            "criteria": record.criteria.to_dict() if record.criteria else None,
        }

    trials = run_parallel(trial)
    report = comparison_report(trials)
    for branch, item in zip(report["branches"], trials):
        branch["run_dir"] = item["run_dir"]
    return report
